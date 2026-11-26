"""Small local task manifests, with no credentials or process identifiers."""
import json
import re

PUBLIC = ("id", "name", "pages", "status", "stage", "progress", "error", "warning", "created")


def persist(task):
    record = {key: task.get(key, "") for key in PUBLIC}
    path = task["folder"] / "task.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def restore(root):
    tasks = {}
    for path in (root / "tasks").glob("*/task.json"):
        if not re.fullmatch(r"[a-f0-9]{32}", path.parent.name) or path.parent.is_symlink():
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(record, dict) or record.get("id") != path.parent.name:
                continue
            if not all(key in record for key in PUBLIC):
                continue
            if not isinstance(record["created"], (int, float)):
                continue
            task = {key: record[key] for key in PUBLIC}
            task.update(folder=path.parent, process=None, queue=None)
            receipt = path.parent / "result.json"
            if task["status"] != "cancelled" and receipt.is_file():
                try:
                    completed = json.loads(receipt.read_text(encoding="utf-8"))
                    if isinstance(completed, dict) and completed.get("status") in {"done", "failed"}:
                        task.update({key: completed[key] for key in ("status", "stage", "progress", "warning", "error") if key in completed})
                except (OSError, ValueError):
                    pass
            if task["status"] in {"running", "preparing"}:
                task.update(status="failed", stage="任务已中断", error="服务上次退出时翻译尚未完成，请重新上传；成功的段落将复用翻译缓存。")
            elif task["status"] == "done" and not (path.parent / "output/translated.pdf").is_file():
                task.update(status="failed", stage="结果文件已不存在", error="请重新上传翻译")
            elif task["status"] not in {"done", "cancelled", "failed"}:
                continue
            tasks[task["id"]] = task
            persist(task)
        except (OSError, ValueError, TypeError):
            continue
    return tasks
