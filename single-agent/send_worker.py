r"""发送工人：独立进程发一条消息。

为什么要单独一个进程：
  - UI 自动化在「人在用电脑」的时候会卡死（点击落空、窗口被抢焦点），
    主进程一旦卡住就再也不能处理下一条消息
  - 独立进程可以设硬超时，超时直接杀掉，主进程不受影响

用法：python send_worker.py <消息文件> <群 username>
"""

from __future__ import annotations

import json
import sys
import faulthandler
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    msg_file, gid = sys.argv[1], sys.argv[2]
    text = Path(msg_file).read_text(encoding="utf-8")

    trace = open(HERE / 'out' / 'send_worker.log', 'a', encoding='utf-8')
    faulthandler.enable(trace)
    faulthandler.dump_traceback_later(20, repeat=True, file=trace)
    print('STAGE initialize', flush=True)
    from wechatauto.guia import quick_send

    # Show() 会先打开账号昵称对应的会话，既多余又可能卡在搜索；直接发目标群。
    print(f'STAGE send target={gid}', flush=True)
    resp = quick_send(text, who=gid, verify=True)
    faulthandler.cancel_dump_traceback_later()
    status = resp.get("status") if hasattr(resp, "get") else resp
    print(f"RESULT status={status}", flush=True)
    if status == "成功":
        return 0
    print(f"DETAIL {str(resp)[:300]}", flush=True)
    return 3


if __name__ == "__main__":
    sys.exit(main())
