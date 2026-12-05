"""T4 QA: 启动后端、预热全公司总览缓存、落盘真实响应后关停服务。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8000/v1/board/overview?as_of=2025-08-01T00:00:00Z"
OUT = ROOT / "T4_overview_real.json"


def wait_ready(proc: subprocess.Popen[bytes], timeout: int = 60) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"uvicorn 提前退出，code={proc.returncode}")
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/docs", timeout=2) as res:
                if res.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise RuntimeError("uvicorn 60 秒内未就绪")


def main() -> int:
    log = (ROOT / "T4_uvicorn.log").open("wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_ready(proc)
        started = time.monotonic()
        request = urllib.request.Request(URL, headers={"X-Tenant-Id": "tenant-e2e-demo"})
        with urllib.request.urlopen(request, timeout=560) as response:
            body = response.read()
            status = response.status
        elapsed = time.monotonic() - started
        payload = json.loads(body)
        OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        data = payload.get("data")
        print(f"HTTP={status} elapsed={elapsed:.1f}s code={payload.get('code')}")
        if data:
            total = data["total"]
            print("total=", json.dumps(total, ensure_ascii=False))
            print("meta=", json.dumps(data["meta"], ensure_ascii=False))
            print("risks=", len(data["risks"]))
            print("history=", len(data["trend"]["history"]), "forecast=", len(data["trend"]["forecast"]))
        else:
            print("message=", payload.get("message"))
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


if __name__ == "__main__":
    raise SystemExit(main())
