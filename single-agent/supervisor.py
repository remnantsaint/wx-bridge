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
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
PY = ROOT / ".venv" / "Scripts" / "python.exe"
LOG = ROOT / "out" / "supervisor.log"
WORKER_LOG = ROOT / "out" / "stdout.log"
STOP_REQUEST = ROOT / "out" / "stop.request"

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


def project_processes() -> list[psutil.Process]:
    """只匹配本目录脚本，不按 Python 进程名批量结束。"""
    scripts = {ROOT / name for name in ("supervisor.py", "bridge.py", "send_worker.py")}
    found = []
    for process in psutil.process_iter(["name", "cmdline"]):
        try:
            args = process.info["cmdline"] or []
            if (process.pid == os.getpid() or "--stop" in args
                    or (process.info["name"] or "").lower() not in {"python.exe", "pythonw.exe"}):
                continue
            # 当前入口仅使用可选的 -u，再接脚本路径；不解析 -c / -m 等命令。
            index = 2 if len(args) > 1 and args[1] == "-u" else 1
            if len(args) <= index or args[index].startswith("-"):
                continue
            script = Path(args[index])
            if not script.is_absolute():
                script = Path(process.cwd()) / script
            if script.resolve() in scripts:
                found.append(process)
        except (psutil.Error, OSError, ValueError):
            continue
    return found


def stop_tree(process: psutil.Process) -> None:
    """同时回收发送子进程和 venv 启动器创建的实际 Python。"""
    try:
        family = [process, *process.children(recursive=True)]
    except psutil.NoSuchProcess:
        return
    for member in family:
        try:
            member.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(family, timeout=3)
    for member in alive:
        try:
            member.kill()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(alive, timeout=3)
    if alive:
        raise RuntimeError(f"无法结束项目进程: {[p.pid for p in alive]}")


def request_stop() -> int:
    STOP_REQUEST.parent.mkdir(exist_ok=True)
    STOP_REQUEST.touch()
    log("stop requested")
    try:
        # 新守护进程会先自行回收子进程；旧版及单独启动的 bridge 使用下方兜底。
        deadline = time.monotonic() + 4
        while project_processes() and time.monotonic() < deadline:
            time.sleep(0.2)
        processes = project_processes()
        # 先结束守护进程，再处理残留工作进程，避免旧版守护重新拉起。
        processes.sort(key=lambda p: "supervisor.py" not in " ".join(p.info["cmdline"] or []))
        for process in processes:
            stop_tree(process)
        if project_processes():
            raise RuntimeError("仍有项目进程在运行")
    except (psutil.Error, OSError, RuntimeError) as exc:
        log(f"stop failed: {exc}")
        return 1
    log("stopped; other Python programs left running")
    return 0


def wait_for_stop(seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if STOP_REQUEST.exists():
            return True
        time.sleep(min(0.2, max(0, deadline - time.monotonic())))
    return STOP_REQUEST.exists()


def supervise() -> None:
    log("===== supervisor.py start "
        f"admin={is_admin()} weixin_procs={weixin_count()} =====")
    STOP_REQUEST.unlink(missing_ok=True)
    fail_streak = 0
    delay = 5
    while True:
        if STOP_REQUEST.exists():
            return
        log("start bridge.py")
        started = time.time()
        try:
            with WORKER_LOG.open("a", encoding="utf-8", errors="replace") as out:
                child = subprocess.Popen(
                    [str(PY), "-u", str(ROOT / "bridge.py")],
                    cwd=str(ROOT), stdout=out, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                try:
                    while child.poll() is None:
                        if wait_for_stop(0.5):
                            log("explicit stop; no restart")
                            return
                    code = child.returncode
                finally:
                    # 主进程结束时也清理其发送进程，避免后台继续操作微信。
                    if child.poll() is None:
                        try:
                            stop_tree(psutil.Process(child.pid))
                        except psutil.NoSuchProcess:
                            pass
        except KeyboardInterrupt:
            log("keyboard stop; no restart")
            return
        except Exception as e:  # 理论上不会，兜底防止 supervisor 本身挂掉
            log(f"spawn failed: {type(e).__name__}: {e}")
            code = -1

        if STOP_REQUEST.exists() or code in (0, 0xC000013A, -1073741510):
            log(f"normal stop code={code}; no restart")
            return

        elapsed = time.time() - started
        if elapsed < 30:          # 起不来（没登录 / 微信没启动）→ 逐步退避
            fail_streak += 1
            delay = min(60, 5 * fail_streak)
        else:
            fail_streak = 0
            delay = 5
        log(f"exit code={code} after {elapsed:.0f}s, retry in {delay}s")
        if wait_for_stop(delay):
            log("stop during retry; no restart")
            return


def main() -> int:
    if sys.argv[1:] == ["--stop"]:
        return request_stop()
    # 不让重复启动的守护进程清除停止标记、反复争抢 bridge 的单实例锁。
    with socket.socket() as lock:
        try:
            lock.bind(("127.0.0.1", 47320))
        except OSError:
            log("supervisor already running; skip duplicate start")
            return 0
        try:
            supervise()
        except KeyboardInterrupt:
            log("keyboard stop; no restart")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
