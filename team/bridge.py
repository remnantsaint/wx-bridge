r"""微信群 @ 机器人 —— StaffDeck 团队桥接进程。

职责分工（重要）：
  - 收消息：本进程（Listener 读本机微信数据库）
  - 想内容：StaffDeck 团队项目领导与成员（账号访问令牌）
  - 发消息：本进程（quick_send 驱动微信界面）

先运行 login.bat 登录、list_teams.bat 查询 team_id，再启动桥接。

用法：
    .\.venv\Scripts\python.exe bridge.py
    .\.venv\Scripts\python.exe bridge.py --config config.json
"""

from __future__ import annotations

import argparse
import json
import time
import subprocess
import sys
import faulthandler
import threading
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "config.json"

SEND_TIMEOUT = 60


def run_sender(msg_file: Path, group_id: str):
    """超时必须结束整个进程树，包括 venv 启动器创建的实际 Python。"""
    process = subprocess.Popen(
        [sys.executable, '-u', str(HERE / 'send_worker.py'), str(msg_file), group_id],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding='utf-8', errors='replace', cwd=str(HERE),
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    try:
        stdout, stderr = process.communicate(timeout=SEND_TIMEOUT)
    except subprocess.TimeoutExpired:
        subprocess.run(
            ['taskkill', '/PID', str(process.pid), '/T', '/F'],
            capture_output=True, timeout=10,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)
        raise
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

AT_STRIP = ("\u2005", "\u2009", "\u00a0")


def normalize_group_content(content: str, sender: str) -> str:
    """群消息在数据库里会带「发送者: \\n」前缀，先剥掉。

    实测格式（别人的消息）：
        'wxid_example:\\n@数字员工\\u2005 帮我查一下报销标准'
    自己发的消息没有这个前缀。
    """
    text = content
    if sender:
        for prefix in (sender + ":", ):
            if text.startswith(prefix):
                text = text[len(prefix):]
                break
    # 前缀后面跟的是换行（有时是空格）
    text = text.lstrip("\r\n ")
    # 兜底：首行形如 "wxid_xxx:" 或 "12345:" 时整行丢掉
    first, sep, rest = text.partition("\n")
    if sep and first.endswith(":") and len(first) <= 64 and " " not in first[:-1]:
        text = rest
    return text


def strip_at(content: str, keywords: list[str]) -> str | None:
    """命中 @关键词 则返回去掉前缀的正文，否则返回 None。

    keywords 是「可能被 @ 到的名字」列表：群昵称和微信昵称可能不一样，
    群昵称可能与账号昵称不同，请把需要响应的名称加入配置。
    """
    text = content
    for ch in AT_STRIP:
        text = text.replace(ch, " ")
    text = text.strip()
    if not text.startswith("@"):
        return None

    for kw in keywords:
        if not kw:
            continue
        prefix = "@" + kw
        if text.startswith(prefix):
            return text[len(prefix):].strip()
    return None                              # @ 的是别人


def load_allowed_senders(wechat: dict) -> frozenset[str] | None:
    """关闭限制时返回 None；开启但名单为空时拒绝所有人。"""
    policy = wechat.get('sender_allowlist', {'enabled': False, 'wxids': []})
    if not isinstance(policy, dict) or type(policy.get('enabled')) is not bool:
        raise ValueError('wechat.sender_allowlist.enabled 必须是 true 或 false')
    ids = policy.get('wxids')
    if not isinstance(ids, list) or any(not isinstance(x, str) or not x.strip() for x in ids):
        raise ValueError('wechat.sender_allowlist.wxids 必须是非空微信内部 ID 组成的数组')
    return frozenset(x.strip() for x in ids) if policy['enabled'] else None


def sender_is_allowed(sender: str, allowed_senders: frozenset[str] | None) -> bool:
    return bool(sender) and (allowed_senders is None or sender in allowed_senders)


class Brain:
    """团队分工由 StaffDeck 完成；桥接持久跟踪请求并等待最终汇总。"""

    def __init__(self, cfg: dict):
        from team_client import TeamClient, TeamConfig
        self.sd = TeamClient(TeamConfig.from_dict(cfg["staffdeck"]), HERE)
        self.sd.me()
        team = self.sd.team()
        print(f"[brain] StaffDeck 团队：{team.get('name')} team={team['id']}")

    def ask(self, question: str, group_id: str, user: str, msg_key: str,
            group_name: str = '', user_name: str = '') -> str:
        if not user:
            raise ValueError('缺少发送者微信 ID，不能创建独立会话')
        from team_client import TeamPending
        scope = json.dumps([group_id, user], ensure_ascii=False, separators=(",", ":"))
        while True:
            try:
                return self.sd.chat(question, scope, msg_key,
                                    title=f"{group_name or group_id} · {user_name or user}")
            except TeamPending as exc:
                print(f"[team-wait] {exc}")
                time.sleep(self.sd.cfg.poll_interval)


def acquire_single_instance() -> bool:
    """只允许一个 bridge 实例（防止多个 supervisor 同时消费群消息）。"""
    import socket
    global _LOCK_SOCK
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 47321))
        s.listen(1)
    except OSError:
        return False
    _LOCK_SOCK = s
    return True


class LockedDB:
    """轮询、群发现和回复校验共用读库缓存，避免同时重建工作副本。"""

    def __init__(self, db):
        self._db = db
        self._lock = threading.RLock()

    def __getattr__(self, name):
        value = getattr(self._db, name)
        if not callable(value):
            return value

        def call(*args, **kwargs):
            with self._lock:
                return value(*args, **kwargs)
        return call


def discover_groups(db) -> dict:
    """只发现群聊，不把私聊注册为监听对象；活动会话补齐联系人表缺失项。"""
    groups = {g['username']: g for g in db.get_groups()
              if (g.get('username') or '').endswith('@chatroom')}
    for session in db.get_sessions(limit=5000):
        group_id = session.get('username') or ''
        if group_id.endswith('@chatroom') and group_id not in groups:
            groups[group_id] = {'username': group_id, 'name': group_id, 'members': []}
    return groups


def display_names(db, groups: dict, group_id: str, sender: str) -> tuple[str, str]:
    group = groups.get(group_id) or {}
    name = group.get('name')
    if not name or name == group_id:
        name = db.group_id_to_name(group_id) or group_id
    for member in group.get('members') or []:
        if member.get('username') == sender:
            nickname = member.get('nick_name') or member.get('remark')
            if nickname:
                return name, nickname
    # 非好友也尝试读取群成员名，取不到才回退微信 ID，不能猜身份。
    for member in db.get_group_members(group_id):
        if member.get('username') == sender:
            nickname = member.get('nick_name') or member.get('remark')
            if nickname:
                return name, nickname
    return name, db.get_nickname(sender) or sender


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = ap.parse_args()

    # 同时写日志文件，便于后台运行时观察
    if not acquire_single_instance():
        print("[lock] 已有微信桥接实例在运行，请先停止单员工版或已有团队版")
        return 0

    log_path = HERE / "out" / "bridge.log"
    log_path.parent.mkdir(exist_ok=True)

    class _Tee:
        def __init__(self, path):
            self.f = open(path, "a", encoding="utf-8", buffering=1)
            self.out = sys.__stdout__

        def write(self, s):
            try:
                self.out.write(s)
            except Exception:
                pass
            self.f.write(s)
            self.f.flush()

        def flush(self):
            try:
                self.out.flush()
            except Exception:
                pass
            self.f.flush()

    sys.stdout = sys.stderr = _Tee(log_path)
    try:  # 原生崩溃（uiautomation/comtypes）时留栈，否则进程会静默消失
        faulthandler.enable(open(HERE / 'out' / 'faulthandler.log', 'a', encoding='utf-8'))
    except Exception:
        pass
    print(f"\n=== 启动 {datetime.now():%Y-%m-%d %H:%M:%S} ===")

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
    allowed_senders = load_allowed_senders(cfg['wechat'])
    if allowed_senders is not None:
        print(f'[access] 提问者限制已开启，允许 {len(allowed_senders)} 个微信 ID；空名单不响应任何人')
    else:
        print('[access] 提问者限制未开启')
    brain = Brain(cfg)  # 登录与团队配置检查先于微信初始化。
    keywords = cfg["wechat"].get("at_keywords") or [cfg["wechat"].get("at_keyword", "")]
    interval = float(cfg["wechat"].get("interval", 1.0))
    self_test_prefix = cfg["wechat"].get("self_test_prefix", "")

    from wechatauto import WeChatDB
    from wechatauto.db import Listener

    started_seq = int(time.time() * 1000) - 1
    db = LockedDB(WeChatDB())
    me = db.wxid
    groups = discover_groups(db)
    print(f"[wechat] 自动发现群聊 self={me} groups={len(groups)}")
    processing_lock = threading.Lock()
    state_lock = threading.RLock()

    def reply(text: str, pending: dict, group_id: str) -> None:
        """在独立子进程里发送，带硬超时——UI 自动化卡死时不能拖垮主进程。"""
        msg_file = HERE / "out" / "outgoing.txt"
        msg_file.write_text(text, encoding="utf-8")
        attempt = 0
        while True:
            attempt += 1
            t0 = time.time()
            try:
                # 上次可能已发送但确认超时：重试前先读库，避免直接重复发送。
                rows = db.get_messages(group_id, limit=500)
                old_ids = {tuple(item) for item in pending['before_ids']}
                if any(
                    (r.get('shard', ''), r.get('local_id')) not in old_ids
                    and int(r.get('sort_seq') or 0) >= pending['before_seq']
                    and r.get('sender_username') == me
                    and (r.get('content') or '').strip() == text.strip()
                    for r in rows
                ):
                    print('[send] 数据库确认回复已发出')
                    return
                p = run_sender(msg_file, group_id)
                lines = [ln for ln in (p.stdout or '').splitlines() if ln.strip()]
                print(f"[send] attempt={attempt} {time.time()-t0:.1f}s rc={p.returncode} {' | '.join(lines[-3:])}")
                if p.returncode == 0:
                    return
                if p.stderr:
                    print(f'[send-stderr] {p.stderr[-1000:]}')
            except subprocess.TimeoutExpired:
                print(f'[send-timeout] attempt={attempt} 超过 {SEND_TIMEOUT}s，已清理发送进程树')
            except Exception as e:
                print(f'[send-err] {type(e).__name__}: {e}')
            print('[send-retry] 回复已保存在 pending_reply.json，10 秒后重试，尚未推进消息进度')
            time.sleep(10)

    def on_message(msg, _l=None):
        # Listener 的不同群工作线程会并发；整个问答/发送串行，不能争用
        # outgoing.txt、pending_reply.json、剪贴板或微信窗口。
        with processing_lock:
            process_message(msg)

    def process_message(msg):
        group_id = msg.get('username') or ''
        if not group_id.endswith('@chatroom'):
            return
        content = normalize_group_content(msg.get("content") or "", msg.get("sender_username") or "")
        sender = msg.get("sender_username") or ""
        if not sender:
            print(f'[skip] {group_id}: 无发送者微信 ID，不创建会话')
            return

        # 单账号自测：自己发的消息以 !test 开头时也当作提问（避免自问自答死循环，
        # 因为回复不会带这个前缀）。生产环境把 self_test_prefix 留空即可。
        self_test = bool(self_test_prefix) and sender == me and content.strip().startswith(self_test_prefix)
        if sender == me and not self_test:
            return

        if self_test:
            body = content.strip()[len(self_test_prefix):].strip()
        else:
            body = strip_at(content, keywords)
            if body is None:
                return
        if not body:
            body = "（空消息）"

        if not sender_is_allowed(sender, allowed_senders):
            group_name, user_name = display_names(db, groups, group_id, sender)
            print(f'[access-denied] 群={group_name} 提问者={user_name} wxid={sender}')
            # 包括重启恢复的旧回复：不再允许的提问者不能继续收取回复，
            # 同时清掉对应待发项，避免占住全局发送队列。
            with state_lock:
                state[group_id] = max(int(msg.get('sort_seq') or 0), state.get(group_id, 0))
                save_state()
            if pending_path.exists():
                previous = json.loads(pending_path.read_text(encoding='utf-8'))
                if (previous['group_id'] == group_id
                        and previous['message'].get('local_id') == msg.get('local_id')
                        and previous['message'].get('shard') == msg.get('shard')):
                    pending_path.unlink()
            return

        ts = datetime.now().strftime("%H:%M:%S")
        group_name, user_name = display_names(db, groups, group_id, sender)
        print(f"\n[{ts}] [{group_name}] {user_name} ({sender}): {body}{'  (self-test)' if self_test else ''}")
        if pending_path.exists():
            pending = json.loads(pending_path.read_text(encoding='utf-8'))
            if (pending['group_id'] != group_id
                    or pending['message'].get('local_id') != msg.get('local_id')
                    or pending['message'].get('shard') != msg.get('shard')):
                raise RuntimeError('上一条回复尚未发送完成')
            answer = pending['answer']
        else:
            try:
                answer = brain.ask(body, group_id, sender,
                                   msg_key=f"{msg.get('shard','')}-{msg.get('local_id','')}",
                                   group_name=group_name, user_name=user_name)
            except Exception as e:
                from team_client import TeamError
                answer = f"团队处理暂未完成：{e}" if isinstance(e, TeamError) else f"团队处理出错：{type(e).__name__}"
                print(f"[err] {e}")
            rows = db.get_messages(group_id, limit=20)
            pending = {
                'message': msg, 'answer': answer, 'group_id': group_id,
                'before_seq': max((int(r.get('sort_seq') or 0) for r in rows), default=0),
                'before_ids': [[r.get('shard', ''), r.get('local_id')] for r in rows],
            }
            temp_pending = pending_path.with_suffix('.tmp')
            temp_pending.write_text(json.dumps(pending, ensure_ascii=False), encoding='utf-8')
            temp_pending.replace(pending_path)
        print(f"[answer] {answer[:200]}")
        try:
            reply(answer, pending, group_id)
            with state_lock:
                state[group_id] = max(int(msg.get('sort_seq') or 0), state.get(group_id, 0))
                save_state()
            pending_path.unlink(missing_ok=True)
        except Exception as e:
            print(f"[send-err] {type(e).__name__}: {e}")
            raise

    # 自己管水位：库自带的 listener_watermark.json 会被 PowerShell 写成带 BOM 的
    # JSON，解析失败后静默变成空字典，于是重启时会「追平到最新」把待处理消息跳过。
    state_path = HERE / "out" / "state.json"
    pending_path = HERE / 'out' / 'pending_reply.json'
    state: dict = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
        except Exception as e:
            print(f"[state] 读取失败，按首次启动处理: {e}")

    def save_state() -> None:
        with state_lock:
            tmp = state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            tmp.replace(state_path)

    if pending_path.exists():
        pending = json.loads(pending_path.read_text(encoding='utf-8'))
        print('[send-recover] 恢复上次未完成的回复')
        message = dict(pending['message'], username=pending['group_id'])
        on_message(message)

    listener = Listener(db, interval=interval, watermark=dict(state), watermark_file="")
    registered = set()

    def register_groups():
        nonlocal groups
        groups = discover_groups(db)
        for group_id, group in groups.items():
            if group_id in registered:
                continue
            with state_lock:
                if group_id not in state:
                    latest = db.get_messages(group_id, limit=1)
                    latest_seq = int(latest[0]['sort_seq']) if latest else 0
                    # 新发现的群要接住程序启动以后到达的首条 @，不回放旧历史。
                    state[group_id] = min(latest_seq, started_seq)
                    save_state()
                listener._watermark[group_id] = int(state[group_id])
            listener.add_listener(group_id, on_message)
            registered.add(group_id)
            print(f"[listen-group] {group.get('name') or group_id} -> {group_id}")

    register_groups()
    listener.start()
    print(f"[listener] 已启动，监听 {len(registered)} 个群；按群和提问者分别建团队会话，团队问答和发送统一排队")

    # 心跳：微信掉线后 Listener 只是空转，不会报错，所以主动探测
    last_beat = time.time()
    online = True
    fails = 0
    exit_code = 0
    try:
        while True:
            time.sleep(1)
            if time.time() - last_beat >= 30:
                last_beat = time.time()
                try:
                    db.get_self_info()
                    register_groups()
                    if not online:
                        print(f"[{datetime.now():%H:%M:%S}] [心跳] 微信已恢复在线")
                    online = True
                    fails = 0
                except Exception as e:
                    fails += 1
                    if online:
                        print(f"[{datetime.now():%H:%M:%S}] [心跳] 微信疑似掉线："
                              f"{type(e).__name__}: {e}")
                        online = False
                    if fails >= 3:
                        # 主动退出：让 supervisor 重新拉起，重新提取密钥和窗口句柄。
                        # 重新登录微信后无需人工干预。
                        print(f"[{datetime.now():%H:%M:%S}] [心跳] 连续 {fails} 次失败，"
                              f"退出以便重新初始化（supervisor 会重启）")
                        exit_code = 1
                        break
    except KeyboardInterrupt:
        print("\n停止…")
    finally:
        listener.stop()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
