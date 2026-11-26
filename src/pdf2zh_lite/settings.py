"""Only three API settings; credentials never enter the distributable source."""
import ctypes
import json
import os
import tomllib
from ctypes import wintypes
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(os.environ.get("PDF2ZH_LITE_DATA", Path.cwd() / ".data")).resolve()


def validate_settings(base_url, model):
    if not isinstance(base_url, str) or not isinstance(model, str):
        raise ValueError("API 地址和模型名称须为文本")
    if any(ord(char) < 32 for char in base_url):
        raise ValueError("API 地址含有无效字符")
    base_url = base_url.strip().rstrip("/")
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or any(char.isspace() for char in parsed.netloc) or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("请填写有效的 API 基础地址，例如 https://api.deepseek.com/v1")
    _ = parsed.port  # Validate invalid/out-of-range ports before using the client.
    if not model.strip() or len(model) > 150:
        raise ValueError("请填写服务商提供的模型名称")
    return base_url, model.strip()


def _dpapi(data: bytes, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(target.pbData)


def load_settings():
    settings = {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "", "remember": True}
    path = ROOT / "settings.json"
    if path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                saved = {}
        except (OSError, ValueError):
            saved = {}
        try:
            url, model = validate_settings(saved.get("base_url", settings["base_url"]), saved.get("model", settings["model"]))
            settings.update(base_url=url, model=model)
        except ValueError:
            pass
        if isinstance(saved.get("remember"), bool):
            settings["remember"] = saved["remember"]
        secret = ROOT / "credential.bin"
        if settings["remember"] and secret.exists() and os.name == "nt":
            try:
                decoded = _dpapi(secret.read_bytes(), decrypt=True).decode()
                try:
                    bound = json.loads(decoded)
                except ValueError:
                    bound = None  # Older local versions saved only the key.
                if isinstance(bound, dict):
                    if bound.get("base_url") == settings["base_url"] and isinstance(bound.get("api_key"), str):
                        settings["api_key"] = bound["api_key"]
                elif bound is None:
                    settings["api_key"] = decoded
            except (OSError, UnicodeError):
                pass
    else:
        # Read the existing local configuration once, without copying it to source.
        legacy = Path.home() / ".config/pdf2zh/config.v3.toml"
        if legacy.exists():
            try:
                detail = tomllib.loads(legacy.read_text(encoding="utf-8")).get("deepseek_detail", {})
                key = detail.get("deepseek_api_key")
                if key and key != "null":
                    settings["api_key"] = key
                    settings["model"] = detail.get("deepseek_model") or settings["model"]
            except (OSError, ValueError):
                pass
    if os.environ.get("PDF2ZH_API_KEY"):
        settings["api_key"] = os.environ["PDF2ZH_API_KEY"]
    return settings


def save_settings(settings):
    ROOT.mkdir(parents=True, exist_ok=True)
    public = {k: settings[k] for k in ["base_url", "model", "remember"]}
    temp = ROOT / "settings.tmp"
    temp.write_text(json.dumps(public, ensure_ascii=False, indent=2), encoding="utf-8")
    secret = ROOT / "credential.bin"
    if settings["remember"] and settings["api_key"] and os.name == "nt":
        bound = json.dumps({"api_key": settings["api_key"], "base_url": settings["base_url"]}).encode()
        encrypted = secret.with_suffix(".tmp")
        encrypted.write_bytes(_dpapi(bound))
        encrypted.replace(secret)
    elif secret.exists():
        secret.unlink()
    temp.replace(ROOT / "settings.json")
