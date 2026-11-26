import argparse
import multiprocessing
import os
import socket
import threading
import time
import urllib.request
import webbrowser

from . import __version__


def main():
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(description="PDF2ZH Lite — 英文 PDF 转中文单语 PDF")
    parser.add_argument("--port", type=int, default=7861)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    os.environ["NO_PROXY"] = ",".join(filter(None, [os.environ.get("NO_PROXY", ""), "localhost", "127.0.0.1"]))
    start_port = args.port
    for _ in range(20):
        url = f"http://127.0.0.1:{args.port}"
        with socket.socket() as probe:
            occupied = probe.connect_ex(("127.0.0.1", args.port)) == 0
        if not occupied:
            break
        try:
            import json
            with urllib.request.urlopen(url + "/health", timeout=2) as response:
                existing = json.load(response)
                if existing.get("direction") != "en-zh-CN":
                    raise ValueError()
            if existing.get("version") != __version__:
                args.port += 1
                continue
            if not args.no_browser:
                webbrowser.open(url)
            print("已打开运行中的 PDF2ZH Lite：" + url)
            return
        except Exception:
            parser.error(f"端口 {args.port} 已被其他程序占用，请使用 --port 指定其他端口")
    else:
        parser.error("连续端口均被占用，请使用 --port 指定其他端口")
    if args.port != start_port:
        print("旧版仍在运行，增强版使用：" + url, flush=True)
    if not args.no_browser:
        def open_when_ready():
            for _ in range(60):
                try:
                    with urllib.request.urlopen(url + "/health", timeout=1):
                        webbrowser.open(url)
                        return
                except Exception:
                    time.sleep(.5)
        threading.Thread(target=open_when_ready, daemon=True).start()
    import uvicorn
    uvicorn.run("pdf2zh_lite.app:app", host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
