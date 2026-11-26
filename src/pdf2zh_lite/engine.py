"""A fixed English → Chinese pipeline, independent of pdf2zh_next."""
import asyncio
import json
import logging
import re
import shutil
from pathlib import Path

STAGES = {
    "Parse PDF and Create Intermediate Representation": "读取 PDF",
    "Detect Scanned File": "检查文字层", "Parse Page Layout": "识别版面",
    "Parse Paragraphs": "整理正文", "Parse Formulas and Styles": "保护公式与样式",
    "Translate Paragraphs": "翻译正文", "Typesetting": "排版中文",
    "Add Fonts": "嵌入字体", "Generate drawing instructions": "生成页面",
    "Subset font": "整理字体", "Save PDF": "保存中文 PDF",
}


class QualityMonitor(logging.Handler):
    def __init__(self):
        super().__init__()
        self.paragraph_errors = 0
        self.unfinished = 0

    def emit(self, record):
        if ".midend.il_translator" in record.name and record.levelno >= logging.ERROR:
            self.paragraph_errors += 1
        if record.name.endswith("translation_quality") and "still found English prose" in record.getMessage():
            self.unfinished += 1


def validate_output(source, translated):
    import pymupdf
    with pymupdf.open(source) as original, pymupdf.open(translated) as result:
        if len(result) != len(original):
            raise ValueError("结果页数与原文不一致，未发布此文件")
        has_chinese = False
        for before, after in zip(original, result):
            text = after.get_text()
            if len(before.get_text().strip()) >= 20 and len(text.strip()) < 5:
                raise ValueError("结果出现异常空白页，未发布此文件")
            has_chinese |= bool(re.search(r"[\u4e00-\u9fff]", text))
        if not has_chinese:
            raise ValueError("结果中未检测到中文文本，请确认 PDF 有可提取的英文正文")


def terminal_event(output_dir, message, queue):
    # The worker saves completion even when no browser is polling the parent.
    receipt = Path(output_dir).parent / "result.json"
    pending = receipt.with_suffix(".tmp")
    pending.write_text(json.dumps(message, ensure_ascii=False), encoding="utf-8")
    pending.replace(receipt)
    queue.put(message)


def worker(input_file, output_dir, settings, queue):
    # Only local task progress crosses the process boundary, never credentials.
    logging.basicConfig(level=logging.WARNING)
    for name in ["httpx", "httpcore", "openai"]:
        logging.getLogger(name).setLevel(logging.ERROR)
    monitor = QualityMonitor()
    logging.getLogger("babeldoc").addHandler(monitor)
    try:
        from babeldoc.assets.assets import warmup
        from babeldoc.format.pdf.high_level import async_translate
        from babeldoc.format.pdf.translation_config import TranslationConfig, WatermarkOutputMode
        from babeldoc.translator.translator import set_translate_rate_limiter
        from .translator import Translator

        queue.put({"status": "running", "stage": "准备字体与版面模型", "progress": 0})
        warmup()
        set_translate_rate_limiter(4)
        translator = Translator("en", "zh-CN", model=settings["model"],
                                base_url=settings["base_url"], api_key=settings["api_key"])
        config = TranslationConfig(
            translator=translator, input_file=Path(input_file), lang_in="en", lang_out="zh-CN",
            doc_layout_model=None, output_dir=Path(output_dir), no_dual=True, no_mono=False,
            watermark_output_mode=WatermarkOutputMode.NoWatermark,
            table_model=None, auto_extract_glossary=False, save_auto_extracted_glossary=False,
            add_formula_placehold_hint=True, qps=4, pool_max_workers=4,
            report_interval=.5, use_rich_pbar=False,
        )

        async def run():
            finished = False
            async for event in async_translate(config):
                kind = event.get("type")
                if kind == "error":
                    raise RuntimeError(str(event.get("error", "翻译失败")))
                if kind == "finish":
                    translator.assert_healthy()
                    if monitor.paragraph_errors:
                        raise ValueError("部分正文段落处理失败，未发布可能漏译的 PDF，请重试")
                    result = event["translate_result"]
                    path = result.no_watermark_mono_pdf_path or result.mono_pdf_path
                    if not path or not Path(path).is_file():
                        raise RuntimeError("翻译结束但未找到中文 PDF")
                    queue.put({"status": "running", "stage": "检查结果文件", "progress": 99})
                    validate_output(input_file, path)
                    target = Path(output_dir) / "translated.pdf"
                    pending = target.with_suffix(".tmp")
                    shutil.copy2(path, pending)
                    pending.replace(target)
                    # Keep exactly one output PDF for this task.
                    for generated in Path(output_dir).glob("*.pdf"):
                        if generated != target:
                            generated.unlink()
                    warning = f"自动补译后仍检测到 {monitor.unfinished} 处可能的英文正文，未能确认全部译完。" if monitor.unfinished else ""
                    terminal_event(output_dir, {"status": "done", "stage": "翻译完成", "progress": 100, "warning": warning}, queue)
                    finished = True
                elif kind in {"progress_update", "progress_start", "progress_end"}:
                    stage = event.get("stage", "")
                    translated_stage = next((v for k, v in STAGES.items() if k.lower() in stage.lower()), "正在处理页面")
                    queue.put({"status": "running", "stage": translated_stage,
                               "progress": min(99, round(event.get("overall_progress", 0)))})
            if not finished:
                raise RuntimeError("翻译未完成，请重试")
        asyncio.run(run())
    except Exception as exc:
        # Do not expose provider response bodies, keys or local tracebacks in the UI.
        message = str(exc)
        if settings.get("api_key"):
            message = message.replace(settings["api_key"], "[hidden]")
        if "401" in message or "Authentication" in type(exc).__name__:
            message = "API Key 无效，请检查设置后重试"
        elif "429" in message:
            message = "翻译服务限流，请稍后重试"
        else:
            message = message[:350] or "翻译失败，请检查 API 设置后重试"
        terminal_event(output_dir, {"status": "failed", "stage": "翻译失败", "error": message}, queue)
    finally:
        logging.getLogger("babeldoc").removeHandler(monitor)
