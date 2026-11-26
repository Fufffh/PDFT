"""Bounded API retries and explicit failure tracking across paragraph threads."""
import threading

import openai
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from babeldoc.translator.translator import OpenAITranslator


class Translator(OpenAITranslator):
    name = "pdf2zh-lite-v2"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.client.max_retries = 0  # One retry layer, at most three requests.
        self.failed = threading.Event()
        self.add_cache_impact_parameters("lite-pipeline", "2")

    @retry(retry=retry_if_exception_type((openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError)),
           stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8), reraise=True)
    def _request(self, text):
        response = self.client.chat.completions.create(
            model=self.model, temperature=0, max_tokens=8192,
            messages=[{"role": "user", "content": text}], timeout=120,
        )
        self.update_token_count(response)
        if not response.choices:
            raise ValueError("模型没有返回译文，请检查 API 服务")
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise ValueError("模型输出被截断，请使用支持更长输出的模型")
        if choice.finish_reason != "stop":
            raise ValueError("模型未正常完成翻译，请检查 API 服务")
        content = choice.message.content
        if not isinstance(content, str) or not content.strip():
            raise ValueError("模型返回空译文，请更换模型或重试")
        return content.strip()

    def do_llm_translate(self, text, rate_limit_params=None):
        if text is None:
            return None
        if self.failed.is_set():
            raise ValueError("此前 API 请求失败，已停止后续请求")
        try:
            return self._request(text)
        except Exception:
            self.failed.set()
            raise

    def do_translate(self, text, rate_limit_params=None):
        return self.do_llm_translate(
            "Translate all English prose into Simplified Chinese. Preserve code, placeholders and technical names. "
            "Output translation only.\n" + text, rate_limit_params)

    def assert_healthy(self):
        if self.failed.is_set():
            raise ValueError("部分 API 请求失败，未发布可能漏译的 PDF。请检查 API 设置或网络后重试；已成功的翻译会复用缓存。")
