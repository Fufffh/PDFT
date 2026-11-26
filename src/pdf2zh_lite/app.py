import asyncio
import multiprocessing as mp
import queue
import shutil
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import pymupdf
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .engine import worker
from .settings import ROOT, load_settings, save_settings, validate_settings
from .tasks import PUBLIC, persist, restore
from . import __version__

STATIC = Path(__file__).parent / "static"
MAX_BYTES = 150 * 1024 * 1024
TASKS = {}
SETTINGS = load_settings()
START_LOCK = asyncio.Lock()
STATE_LOCK = threading.RLock()


@asynccontextmanager
async def lifespan(app):
    ROOT.mkdir(parents=True, exist_ok=True)
    TASKS.update(restore(ROOT))
    yield
    for task in TASKS.values():
        refresh(task)
        process = task.get("process")
        if process and process.is_alive():
            process.terminate()
            process.join(5)
        if task.get("queue"):
            task["queue"].close()
            task["queue"] = None
        if task["status"] == "running":
            task.update(status="failed", stage="任务已中断", error="服务已关闭，请重新上传翻译；成功的段落将复用缓存。")
        persist(task)


app = FastAPI(title="PDF2ZH Lite", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def local_requests(request: Request, call_next):
    host = request.headers.get("host", "").split(":")[0]
    origin = request.headers.get("origin")
    if host not in {"127.0.0.1", "localhost", "testserver"}:
        return JSONResponse({"detail": "仅支持本机访问"}, status_code=403)
    if request.method not in {"GET", "HEAD"} and origin:
        parsed = urlsplit(origin)
        if parsed.netloc != request.headers.get("host"):
            return JSONResponse({"detail": "请求来源无效"}, status_code=403)
    return await call_next(request)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/settings")
def settings():
    return {"base_url": SETTINGS["base_url"], "model": SETTINGS["model"],
            "has_key": bool(SETTINGS["api_key"]), "remember": SETTINGS["remember"]}


@app.post("/api/settings")
async def update_settings(request: Request):
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("设置格式无效")
        url, model = validate_settings(body.get("base_url", ""), body.get("model", ""))
        if not isinstance(body.get("api_key", ""), str):
            raise ValueError("API Key 须为文本")
        explicit_key = body.get("api_key", "").strip()
        if url != SETTINGS["base_url"].rstrip("/") and not explicit_key:
            raise ValueError("更换 API 地址后请重新填写 API Key，避免误用旧服务的密钥")
        key = explicit_key or SETTINGS["api_key"]
        if not key:
            raise ValueError("请填写 API Key")
        if not isinstance(body.get("remember", True), bool):
            raise ValueError("记住设置须为布尔值")
        updated = {"base_url": url, "model": model, "api_key": key, "remember": body.get("remember", True)}
        save_settings(updated)
        SETTINGS.update(updated)
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"saved": True, "has_key": True}


def refresh(task):
    with STATE_LOCK:
        return _refresh(task)


def _refresh(task):
    events = task.get("queue")
    if events:
        while True:
            try:
                task.update(events.get_nowait())
            except queue.Empty:
                break
    process = task.get("process")
    if process and not process.is_alive() and task["status"] == "running":
        # A process may exit just before its queue feeder flushes.
        try:
            task.update(events.get(timeout=.3))
        except queue.Empty:
            task.update(status="failed", stage="翻译中断", error="翻译进程意外退出，请重试")
    result = {k: task.get(k, "") for k in PUBLIC}
    if result != task.get("_saved"):
        persist(task)
        task["_saved"] = result.copy()
    return result


@app.get("/api/tasks/latest")
def latest_task():
    if not TASKS:
        return {"task": None}
    # Prefer an active task over an older result selected in another tab.
    tasks = [refresh(task) for task in list(TASKS.values())]
    active = [task for task in tasks if task["status"] == "running"]
    return {"task": max(active or tasks, key=lambda task: task["created"])}


@app.post("/api/tasks")
async def create_task(file: UploadFile = File(...)):
    async with START_LOCK:
        return await _create_task(file)


async def _create_task(file):
    for task in list(TASKS.values()):
        refresh(task)
        if task["status"] in {"running", "preparing"}:
            raise HTTPException(409, "已有文件正在翻译，请完成或取消后再上传")
    if not SETTINGS["api_key"]:
        raise HTTPException(400, "请先填写 API 设置")
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "请选择 PDF 文件")
    task_id = uuid.uuid4().hex
    folder = ROOT / "tasks" / task_id
    folder.mkdir(parents=True)
    source = folder / "source.pdf"
    size = 0
    try:
        with source.open("wb") as stream:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise HTTPException(413, "文件超过 150 MB，请拆分后再上传")
                stream.write(chunk)
        with pymupdf.open(source) as pdf:
            if pdf.needs_pass:
                raise HTTPException(400, "请先解除 PDF 密码，再上传")
            pages = len(pdf)
            if not pages:
                raise HTTPException(400, "PDF 没有可翻译的页面")
        context = mp.get_context("spawn")
        events = context.Queue()
        output_dir = folder / "output"
        output_dir.mkdir()
        process = context.Process(target=worker, args=(str(source), str(output_dir), SETTINGS.copy(), events), daemon=False)
        task = {"id": task_id, "name": Path(file.filename.replace("\\", "/")).name,
                "pages": pages, "status": "running", "stage": "准备翻译", "progress": 0,
                "error": "", "warning": "", "created": time.time(), "folder": folder, "queue": events, "process": process}
        persist(task)
        process.start()
        TASKS[task_id] = task
    except HTTPException:
        shutil.rmtree(folder)
        raise
    except Exception:
        TASKS.pop(task_id, None)
        shutil.rmtree(folder)
        raise HTTPException(400, "无法读取 PDF，请确认文件完整后重试") from None
    finally:
        await file.close()
    return refresh(task)


def get_task(task_id):
    if task_id not in TASKS:
        raise HTTPException(404, "任务不存在，请重新上传")
    return TASKS[task_id]


@app.get("/api/tasks/{task_id}")
def task_status(task_id: str):
    return refresh(get_task(task_id))


@app.post("/api/tasks/{task_id}/cancel")
def cancel_task(task_id: str):
    with STATE_LOCK:
        return _cancel_task(task_id)


def _cancel_task(task_id):
    task = get_task(task_id)
    refresh(task)
    if task["status"] == "running":
        process = task["process"]
        if process.is_alive():
            process.terminate()
            process.join(5)
        task.update(status="cancelled", stage="已取消", error="")
        task["queue"].close()
        task["queue"] = None
    return refresh(task)


@app.get("/api/tasks/{task_id}/download")
def download(task_id: str):
    task = get_task(task_id)
    refresh(task)
    path = task["folder"] / "output" / "translated.pdf"
    if task["status"] != "done" or not path.is_file():
        raise HTTPException(409, "中文 PDF 尚未生成")
    return FileResponse(path, media_type="application/pdf", filename=Path(task["name"]).stem + "-中文.pdf")


@app.get("/health")
def health():
    return {"ok": True, "version": __version__, "direction": "en-zh-CN", "output": "mono"}


app.mount("/static", StaticFiles(directory=STATIC), name="static")
