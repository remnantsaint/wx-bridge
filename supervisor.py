r"""守护进程（Python 版，替代 PowerShell supervisor）。

为什么不用 PowerShell：
  计划任务里用 `-WindowStyle Hidden` 拉起 powershell 时，进程会卡在控制台
  初始化，一个字节的日志都写不出来。用 pythonw.exe 根本没有控制台，稳定。

计划任务的动作：
  .venv\Scripts\pythonw.exe supervisor.py（工作目录为项目根目录）
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = ROOT / ".venv" / "Scripts" / "python.exe"
LOG = ROOT / "out" / "supervisor.log"
WORKER_LOG = ROOT / "out" / "stdout.log"

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("PYTHONUTF8", "1")
tmp = ROOT / "tmp"
tmp.mkdir(exist_ok=True)
os.environ["TEMP"] = str(tmp)
os.environ["TMP"] = str(tmp)


def log(msg: str) -> None:
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def weixin_count() -> int:
    try:
        import psutil
        return sum(1 for p in psutil.process_iter(["name"])
                   if (p.info["name"] or "").lower() == "weixin.exe")
    except Exception:
        return -1


def main() -> None:
    log("===== supervisor.py start "
        f"admin={is_admin()} weixin_procs={weixin_count()} =====")

    fail_streak = 0
    delay = 5
    while True:
        log("start bridge.py")
        started = time.time()
        try:
            with WORKER_LOG.open("a", encoding="utf-8", errors="replace") as out:
                code = subprocess.call(
                    [str(PY), str(ROOT / "bridge.py")],
                    cwd=str(ROOT), stdout=out, stderr=subprocess.STDOUT,
                )
        except Exception as e:  # 理论上不会，兜底防止 supervisor 本身挂掉
            log(f"spawn failed: {type(e).__name__}: {e}")
            code = -1

        elapsed = time.time() - started
        if elapsed < 30:          # 起不来（没登录 / 微信没启动）→ 逐步退避
            fail_streak += 1
            delay = min(60, 5 * fail_streak)
        else:
            fail_streak = 0
            delay = 5
        log(f"exit code={code} after {elapsed:.0f}s, retry in {delay}s")
        time.sleep(delay)


if __name__ == "__main__":
    main()
