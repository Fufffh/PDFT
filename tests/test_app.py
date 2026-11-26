import os
import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf
from fastapi.testclient import TestClient

from pdf2zh_lite import app as module
from pdf2zh_lite import settings
from babeldoc.format.pdf.translation_quality import unfinished_prose, repair_incomplete_translation
from pdf2zh_lite.tasks import restore
from pdf2zh_lite.engine import terminal_event


class Process:
    def __init__(self, **kwargs):
        self.alive = False
    def start(self):
        self.alive = True
    def is_alive(self):
        return self.alive
    def terminate(self):
        self.alive = False
    def join(self, *args):
        pass


class Events(queue.Queue):
    def close(self):
        pass


class Context:
    Queue = Events
    Process = Process


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patches = [patch.object(module, "ROOT", self.root),
                        patch.object(settings, "ROOT", self.root),
                        patch.object(module, "TASKS", {}),
                        patch.object(module, "SETTINGS", dict(base_url="https://api.example.com/v1", model="test", api_key="test-secret", remember=True)),
                        patch.object(module.mp, "get_context", return_value=Context())]
        for p in self.patches:
            p.start()
        self.client = TestClient(module.app)
        self.client.__enter__()
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((72, 72), "This is a PDF translation test.")
            self.pdf = pdf.tobytes()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def upload(self, content=None, name="test.pdf"):
        return self.client.post("/api/tasks", files={"file": (name, self.pdf if content is None else content, "application/pdf")})

    def test_fixed_single_output_health(self):
        result = self.client.get("/health").json()
        self.assertEqual((result["direction"], result["output"]), ("en-zh-CN", "mono"))
        self.assertEqual(self.client.get("/docs").status_code, 404)

    def test_settings_never_return_secret(self):
        response = self.client.get("/api/settings")
        self.assertTrue(response.json()["has_key"])
        self.assertNotIn("test-secret", response.text)
        self.assertNotIn("api_key", response.json())

    def test_reject_cross_origin_and_foreign_host(self):
        self.assertEqual(self.client.post("/api/settings", json={}, headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.client.get("/", headers={"Host": "evil.example"}).status_code, 403)

    def test_reject_bad_settings(self):
        for body in [[], {"base_url": 4}, {"base_url": "https://user:pass@example.com", "model": "x"}, {"base_url": "file:///tmp", "model": "x"}]:
            self.assertEqual(self.client.post("/api/settings", json=body).status_code, 400)

    def test_changed_endpoint_requires_explicit_key(self):
        response = self.client.post("/api/settings", json={"base_url": "https://other.example/v1", "model": "test", "api_key": ""})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(module.SETTINGS["base_url"], "https://api.example.com/v1")
        self.assertFalse((self.root / "settings.json").exists())

    def test_bad_endpoint_ports_and_types(self):
        for endpoint in ["https://example.com:abc", "https://example.com:99999", "https://bad host/v1", "https://example.com/\n"]:
            response = self.client.post("/api/settings", json={"base_url": endpoint, "model": "test", "api_key": "new-key"})
            self.assertEqual(response.status_code, 400)

    def test_corrupt_public_settings_do_not_crash(self):
        (self.root / "settings.json").write_text('{"base_url": 42, "model": null, "remember": "no"}')
        loaded = settings.load_settings()
        self.assertEqual(loaded["base_url"], "https://api.deepseek.com/v1")
        self.assertIs(loaded["remember"], True)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_encrypted_key_is_bound_to_endpoint(self):
        settings.save_settings(module.SETTINGS)
        path = self.root / "settings.json"
        public = json.loads(path.read_text(encoding="utf-8"))
        public["base_url"] = "https://other.example/v1"
        path.write_text(json.dumps(public), encoding="utf-8")
        self.assertEqual(settings.load_settings()["api_key"], "")

    def test_key_blank_preserves_key_and_encrypted_storage(self):
        response = self.client.post("/api/settings", json={"base_url": "https://api.example.com/v1/", "model": "test", "api_key": "", "remember": True})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("test-secret", (self.root / "settings.json").read_text())
        self.assertEqual(module.SETTINGS["api_key"], "test-secret")
        if os.name == "nt":
            self.assertNotIn(b"test-secret", (self.root / "credential.bin").read_bytes())
            self.assertEqual(settings.load_settings()["api_key"], "test-secret")

    def test_reject_invalid_pdf_and_extension(self):
        self.assertEqual(self.upload(name="test.txt").status_code, 400)
        self.assertEqual(self.upload(b"not a pdf").status_code, 400)
        self.assertEqual(list((self.root / "tasks").iterdir()), [])

    def test_password_protected_pdf(self):
        with pymupdf.open(stream=self.pdf, filetype="pdf") as pdf:
            encrypted = pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="password", owner_pw="owner")
        self.assertEqual(self.upload(encrypted).status_code, 400)

    def test_upload_single_task_and_cancel(self):
        response = self.upload(name="../../sample.pdf")
        self.assertEqual(response.status_code, 200)
        task = response.json()
        self.assertEqual(task["name"], "sample.pdf")
        self.assertEqual(task["pages"], 1)
        self.assertEqual(self.upload().status_code, 409)
        self.assertEqual(self.client.get(f"/api/tasks/{task['id']}/download").status_code, 409)
        result = self.client.post(f"/api/tasks/{task['id']}/cancel").json()
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self.upload().status_code, 200)

    def test_worker_events_and_one_download(self):
        task_id = self.upload().json()["id"]
        task = module.TASKS[task_id]
        (task["folder"] / "output" / "translated.pdf").write_bytes(self.pdf)
        task["queue"].put({"status": "done", "stage": "完成", "progress": 100})
        task["process"].terminate()
        result = self.client.get(f"/api/tasks/{task_id}").json()
        self.assertEqual(result["status"], "done")
        response = self.client.get(f"/api/tasks/{task_id}/download")
        self.assertEqual(response.content, self.pdf)
        self.assertIn("application/pdf", response.headers["content-type"])

    def test_completed_task_can_be_restored_with_download(self):
        task_id = self.upload().json()["id"]
        task = module.TASKS[task_id]
        (task["folder"] / "output/translated.pdf").write_bytes(self.pdf)
        task["queue"].put({"status": "done", "stage": "完成", "progress": 100})
        task["process"].terminate()
        self.client.get(f"/api/tasks/{task_id}")
        manifest = (task["folder"] / "task.json").read_text(encoding="utf-8")
        self.assertNotIn("test-secret", manifest)
        self.assertNotIn("api_key", manifest)
        module.TASKS.clear()
        module.TASKS.update(restore(self.root))
        self.assertEqual(self.client.get("/api/tasks/latest").json()["task"]["id"], task_id)
        self.assertEqual(self.client.get(f"/api/tasks/{task_id}/download").content, self.pdf)

    def test_incomplete_task_restored_as_interrupted(self):
        task_id = self.upload().json()["id"]
        restored = restore(self.root)[task_id]
        self.assertEqual(restored["status"], "failed")
        self.assertIsNone(restored["process"])
        self.assertIsNone(restored["queue"])

    def test_completion_without_browser_poll_survives_restart(self):
        task_id = self.upload().json()["id"]
        task = module.TASKS[task_id]
        output = task["folder"] / "output"
        (output/"translated.pdf").write_bytes(self.pdf)
        terminal_event(output, {"status": "done", "stage": "完成", "progress": 100, "warning": ""}, task["queue"])
        # Deliberately do not call the status endpoint to drain the worker queue.
        restored = restore(self.root)[task_id]
        self.assertEqual(restored["status"], "done")

    def test_cancellation_wins_over_old_completion_receipt(self):
        task_id = self.upload().json()["id"]
        task = module.TASKS[task_id]
        self.client.post(f"/api/tasks/{task_id}/cancel")
        (task["folder"]/"result.json").write_text(json.dumps({"status": "done", "progress": 100}))
        self.assertEqual(restore(self.root)[task_id]["status"], "cancelled")

    def test_missing_result_does_not_restore_as_success(self):
        task_id = self.upload().json()["id"]
        task = module.TASKS[task_id]
        task["queue"].put({"status": "done", "stage": "完成", "progress": 100})
        self.client.get(f"/api/tasks/{task_id}")
        self.assertEqual(restore(self.root)[task_id]["status"], "failed")

    def test_process_failure_is_visible(self):
        task_id = self.upload().json()["id"]
        module.TASKS[task_id]["process"].terminate()
        result = self.client.get(f"/api/tasks/{task_id}").json()
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["error"])


class TranslationQualityTests(unittest.TestCase):
    def test_only_english_prose_triggers_repair(self):
        self.assertTrue(unfinished_prose("This is an untranslated sentence in the document."))
        self.assertFalse(unfinished_prose("采用 BiFormer VSA tile token 算法。"))
        self.assertFalse(unfinished_prose("<code>This is an untranslated sentence in the document.</code>"))

    def test_repair_rejects_missing_formula_placeholder(self):
        class Engine:
            def llm_translate(self, *args, **kwargs):
                return "这是译文。"
        source = "This is a long sentence in the document {v1}."
        self.assertEqual(repair_incomplete_translation(Engine(), source, source, "zh-CN"), source)

    def test_repair_accepts_intact_formula_placeholder(self):
        class Engine:
            def llm_translate(self, *args, **kwargs):
                return "这是文档中的长句 {v1}。"
        source = "This is a long sentence in the document {v1}."
        self.assertEqual(repair_incomplete_translation(Engine(), source, source, "zh-CN"), "这是文档中的长句 {v1}。")

    def test_repair_rejects_swapped_formulas(self):
        class Engine:
            def llm_translate(self, *args, **kwargs):
                return "公式 {v2} 优于 {v1}。"
        source = "This is a long sentence in the document {v1} and {v2}."
        self.assertEqual(repair_incomplete_translation(Engine(), source, source, "zh-CN"), source)

    def test_repair_rejects_reordered_style_tags(self):
        class Engine:
            def llm_translate(self, *args, **kwargs):
                return "<b2>译文</b2><b1>正文</b1>"
        source = "<b1>This is a long sentence in the document.</b1><b2>Another part.</b2>"
        self.assertEqual(repair_incomplete_translation(Engine(), source, source, "zh-CN"), source)
