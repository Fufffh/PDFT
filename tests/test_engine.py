import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pymupdf

from pdf2zh_lite.engine import QualityMonitor, validate_output, worker
from pdf2zh_lite.translator import Translator


def response(content="测试译文", reason="stop"):
    return SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason=reason, message=SimpleNamespace(content=content))])


class TranslatorTests(unittest.TestCase):
    def setUp(self):
        self.translator = Translator("en", "zh-CN", model="test", base_url="https://example.invalid/v1", api_key="fake-key")
        self.request = self.translator.client.chat.completions.create = Mock()

    def tearDown(self):
        self.translator.client.close()

    def test_empty_and_truncated_outputs_block_success(self):
        for content, reason in [("", "stop"), (None, "stop"), ("译文", "length"), ("", "content_filter")]:
            self.translator.failed.clear()
            self.request.return_value = response(content, reason)
            with self.assertRaises(ValueError):
                self.translator.do_llm_translate("English paragraph")
            with self.assertRaises(ValueError):
                self.translator.assert_healthy()

    def test_api_failure_stops_following_requests(self):
        self.request.side_effect = ValueError("provider failure")
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.translator.do_llm_translate("English paragraph")
        self.assertEqual(self.request.call_count, 1)
        self.assertTrue(self.translator.failed.is_set())

    def test_normal_response_and_capability_probe(self):
        self.request.return_value = response()
        self.assertIsNone(self.translator.do_llm_translate(None))
        self.assertEqual(self.request.call_count, 0)
        self.assertEqual(self.translator.do_llm_translate("English"), "测试译文")
        self.translator.assert_healthy()
        self.assertEqual(self.translator.client.max_retries, 0)


class OutputTests(unittest.TestCase):
    def test_rejects_missing_chinese_blank_pages_and_wrong_page_count(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder)/"source.pdf", Path(folder)/"result.pdf"
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((72,72), "This is a sufficiently long English paragraph.")
                pdf.save(source)
            for pages, text in [(1, ""), (1, "English prose remains untranslated."), (2, "中文译文")]:
                with pymupdf.open() as pdf:
                    for _ in range(pages):
                        page = pdf.new_page()
                        if text:
                            page.insert_text((72,72), text, fontname="china-s")
                    pdf.save(target)
                with self.assertRaises(ValueError):
                    validate_output(source, target)
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((72,72), "这是中文译文。", fontname="china-s")
                pdf.save(target)
            validate_output(source, target)

    def test_quality_monitor_tracks_errors_and_unresolved_prose(self):
        monitor = QualityMonitor()
        monitor.emit(logging.LogRecord("babeldoc.format.pdf.document_il.midend.il_translator", logging.ERROR, "", 0, "paragraph error", (), None))
        monitor.emit(logging.LogRecord("babeldoc.format.pdf.translation_quality", logging.WARNING, "", 0, "Translation completeness check still found English prose after two retries", (), None))
        self.assertEqual((monitor.paragraph_errors, monitor.unfinished), (1,1))

    def test_swallowed_api_failure_cannot_publish_pdf(self):
        translator = Mock(spec=Translator)
        translator.assert_healthy.side_effect = ValueError("API 请求失败")
        async def events(config):
            yield {"type": "finish", "translate_result": Mock()}
        messages = Mock()
        with tempfile.TemporaryDirectory() as folder, \
             patch("babeldoc.assets.assets.warmup"), \
             patch("babeldoc.format.pdf.high_level.async_translate", events), \
             patch("babeldoc.format.pdf.translation_config.TranslationConfig"), \
             patch("pdf2zh_lite.translator.Translator", return_value=translator):
            output = Path(folder)/"output"
            output.mkdir()
            worker("unused.pdf", output, {"model": "test", "base_url": "https://example.invalid/v1", "api_key": "fake-key"}, messages)
            self.assertEqual(messages.put.call_args.args[0]["status"], "failed")
            self.assertFalse((output/"translated.pdf").exists())
