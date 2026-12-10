"""StaffDeck 团队接口客户端：登录身份、持久会话、任务跟踪和最终汇总。"""
from __future__ import annotations

import json
import logging
import socket
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
log = logging.getLogger(__name__)


class TeamError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class LoginRequired(TeamError):
    pass


class TransportError(TeamError):
    pass


class TeamPending(TeamError):
    """远端仍在运行；保留本地记录，调用方应继续等待而非重新提交。"""


class UncertainSubmission(TeamError):
    """POST 可能已生效；接口未提供幂等契约，禁止自动重发。"""


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.name + ".", suffix=".tmp", delete=False) as f:
            temp = Path(f.name)
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.flush()
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


@dataclass
class TeamConfig:
    base_url: str
    tenant_id: str = ""
    team_id: str = ""
    request_timeout: float = 180
    poll_interval: float = 3
    wait_timeout: float = 900

    def __post_init__(self):
        self.base_url = self.base_url.rstrip("/")
        url = urllib.parse.urlsplit(self.base_url)
        if url.username or url.password or url.query or url.fragment or not url.hostname:
            raise TeamError("base_url 应填写网站根地址，不包含账号、查询参数或片段")
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise TeamError("登录账号必须使用 HTTPS；仅本机调试允许 HTTP")
        if url.path.endswith(("/api/v1", "/api/enterprise/teams")):
            raise TeamError("团队版 base_url 填网站根地址，不要附加 /api/v1")
        if min(self.request_timeout, self.poll_interval, self.wait_timeout) <= 0:
            raise TeamError("超时和轮询间隔必须大于零")

    @classmethod
    def from_dict(cls, data):
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 不把登录密码或 Bearer Token 带到重定向后的地址。
        raise TeamError("接口发生重定向，请在配置中填写最终 HTTPS 网站根地址", code)


class TeamClient:
    def __init__(self, cfg: TeamConfig, root=ROOT):
        self.cfg = cfg
        self.root = Path(root)
        self.auth_path = self.root / "out" / "auth.json"
        self.state_path = self.root / "out" / "team_state.json"
        try:
            import truststore
        except ImportError as exc:
            raise TeamError("缺少 truststore，请先运行 setup.bat 安装项目依赖") from exc
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context))

    def auth(self):
        data = read_json(self.auth_path, {})
        if data.get("base_url") != self.cfg.base_url or not data.get("token"):
            raise LoginRequired("请先运行 login.bat 登录当前网站；账号 Token 与员工 API Key 不通用")
        user = data.get("user") or {}
        if not user.get("id") or not user.get("tenant_id"):
            raise LoginRequired("登录记录不完整，请重新运行 login.bat")
        if self.cfg.tenant_id and self.cfg.tenant_id != user["tenant_id"]:
            raise TeamError("配置的 tenant_id 与登录账号不一致")
        if getattr(self, "_bound_actor", None) not in (None, (user["id"], user["tenant_id"])):
            raise LoginRequired("登录账号已切换，请先停止桥接再重新启动；旧任务记录仍保留")
        return data

    def _request(self, method, path, body=None, *, authenticated=True, token=None):
        if token is None and authenticated:
            token = self.auth()["token"]  # 每次读文件，重新登录后运行中的等待任务可继续。
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.cfg.base_url + path, data=data, headers=headers, method=method)
        secrets = [value for value in (token, (body or {}).get("password")) if value]
        try:
            with self.opener.open(req, timeout=self.cfg.request_timeout) as response:
                payload = response.read()
            return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as exc:
            # 不记录完整请求头、请求体或任意响应字段，避免密码/Token 回显。
            if exc.code == 401 and authenticated:
                raise LoginRequired("登录已失效，请重新运行 login.bat；运行中的任务会保留", 401) from exc
            try:
                payload = json.loads(exc.read())
                detail = payload.get("detail", "") if isinstance(payload, dict) else ""
                detail = detail if isinstance(detail, str) else "请求参数或权限不符合服务端要求"
            except (ValueError, OSError):
                detail = "服务端未返回 JSON 错误信息"
            for secret in secrets:
                detail = detail.replace(secret, "[已隐藏]")
            raise TeamError(f"{method} {path.split('?')[0]}：HTTP {exc.code} {detail[:300]}", exc.code) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise TransportError("连接或证书校验失败，请检查网络、系统证书和代理设置") from exc
        except (ValueError, UnicodeError) as exc:
            raise TeamError("接口未返回预期 JSON，请核对网站根地址及部署版本") from exc

    def login(self, tenant_id, username, password):
        if not all((tenant_id.strip(), username.strip(), password)):
            raise TeamError("租户 ID、用户名和密码不能为空；不要猜测租户 ID")
        result = self._request("POST", "/api/auth/login", {
            "tenant_id": tenant_id.strip(), "username": username.strip(), "password": password,
        }, authenticated=False)
        if result.get("password_change_required"):
            raise TeamError("账号需要修改初始密码，请先在网页完成修改后再登录")
        token = result.get("token") or result.get("access_token")
        if not isinstance(token, str) or not token:
            raise TeamError("登录接口没有返回 Token；单点登录环境可使用 --import-token")
        return self.import_token(token)

    def import_token(self, token):
        token = token.strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token or token.startswith("sd_live_"):
            raise TeamError("这里需要网页登录访问令牌，不是员工的 sd_live_ API Key")
        user = self._request("GET", "/api/auth/me", token=token)
        if not isinstance(user, dict) or not user.get("id") or not user.get("tenant_id"):
            raise TeamError("账号信息格式不兼容，未保存 Token")
        if self.cfg.tenant_id and user["tenant_id"] != self.cfg.tenant_id:
            raise TeamError("登录账号与配置的 tenant_id 不一致，未保存 Token")
        write_json(self.auth_path, {"base_url": self.cfg.base_url, "token": token,
                                   "user": {k: user.get(k) for k in ("id", "tenant_id", "username", "display_name", "role")}})
        return user

    def me(self):
        user = self._request("GET", "/api/auth/me")
        if not isinstance(user, dict):
            raise TeamError("账号接口格式不兼容")
        saved = self.auth()
        if user.get("id") != saved["user"]["id"] or user.get("tenant_id") != saved["user"]["tenant_id"]:
            raise LoginRequired("登录身份已改变，请重新登录后再启动")
        self._bound_actor = (user["id"], user["tenant_id"])
        return user

    def _path(self, suffix="", team=True):
        path = "/api/enterprise/teams"
        if team:
            if not self.cfg.team_id:
                raise TeamError("请先运行 list_teams.bat，将目标 team_id 填入 config.json")
            path += "/" + urllib.parse.quote(self.cfg.team_id, safe="")
        path += suffix
        return path + "?" + urllib.parse.urlencode({"tenant_id": self.auth()["user"]["tenant_id"]})

    def teams(self):
        result = self._request("GET", self._path(team=False))
        if not isinstance(result, list) or any(not isinstance(row, dict) or not row.get("id") for row in result):
            raise TeamError("团队列表格式不兼容")
        return result

    def team(self):
        result = self._request("GET", self._path())
        if not isinstance(result, dict) or result.get("id") != self.cfg.team_id:
            raise TeamError("团队信息不兼容或 team_id 不匹配")
        if result.get("status", "active") != "active":
            raise TeamError("目标团队当前未启用")
        if not any(isinstance(member, dict) and member.get("role") == "leader" for member in result.get("members", [])):
            raise TeamError("目标团队尚未设置项目领导，请先在网页设置")
        return result

    def _messages(self, sid):
        result = self._request("GET", self._path("/conversations/" + urllib.parse.quote(sid, safe="") + "/messages"))
        if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
            raise TeamError("团队会话消息格式不兼容")
        return result

    def _post_chat(self, message, sid=None):
        body = {"tenant_id": self.auth()["user"]["tenant_id"], "message": message}
        if sid:
            body["session_id"] = sid
        result = self._request("POST", self._path("/tl/chat").split("?")[0], body)
        if not isinstance(result, dict) or not result.get("session_id") or not isinstance(result.get("created_tasks", []), list):
            raise TeamError("团队提交结果格式不兼容；请检查站内是否已经产生任务")
        return result

    @contextmanager
    def _exclusive(self):
        with socket.socket() as lock:
            try:
                lock.bind(("127.0.0.1", 47324))
            except OSError as exc:
                raise TeamError("已有团队请求处理进程，请等待它完成或先停止团队桥接") from exc
            yield

    def chat(self, question, scope, request_key, title=""):
        with self._exclusive():
            return self._chat(question, scope, request_key, title)

    def _chat(self, question, scope, request_key, title):
        auth = self.auth()
        identity = [self.cfg.base_url, auth["user"]["tenant_id"], auth["user"]["id"], self.cfg.team_id, scope]
        import hashlib
        scope_id = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
        key = hashlib.sha256((scope_id + ":" + request_key).encode()).hexdigest()
        state = read_json(self.state_path, {"sessions": {}, "jobs": {}})
        job = state["jobs"].get(key)
        if job is None:
            sid = state["sessions"].get(scope_id)
            job = {"phase": "submitting", "session_id": sid, "task_ids": [], "run_ids": [], "request_id": key[:12]}
            state["jobs"][key] = job
            write_json(self.state_path, state)  # 在非幂等 POST 之前落盘。
            self._submit(state, job, question, sid)
            state["sessions"][scope_id] = job["session_id"]
            write_json(self.state_path, state)
            if title:
                try:
                    self._request("PUT", "/api/chat/sessions/" + urllib.parse.quote(job["session_id"], safe=""),
                                  {"tenant_id": auth["user"]["tenant_id"], "title": title[:180] + " · TL 对话"})
                except TeamError:
                    log.warning("团队会话已建立，但未能更新显示标题；不影响会话 ID")
        if job.get("session_id") and state["sessions"].get(scope_id) != job["session_id"]:
            state["sessions"][scope_id] = job["session_id"]
            write_json(self.state_path, state)
        if job["phase"] in {"submitting", "summarizing", "uncertain"}:
            raise UncertainSubmission(f"请求 {job['request_id']} 可能已经提交。请在 StaffDeck 核对任务，禁止自动重发；记录在 out/team_state.json")
        if job["phase"] == "failed":
            raise TeamError(job["error"])
        if job["phase"] == "done":
            return job["answer"]
        return self._wait(state, job)

    def _submit(self, state, job, question, sid):
        try:
            response = self._post_chat(question, sid)
        except TeamError as exc:
            definite = exc.status is not None and 400 <= exc.status < 500
            job.update(phase="failed" if definite else "uncertain", error=str(exc))
            write_json(self.state_path, state)
            if definite:
                raise
            raise UncertainSubmission(f"请求 {job['request_id']} 的提交结果未知，请在 StaffDeck 核对后处理；不会自动重复派任务") from exc
        job["session_id"] = response["session_id"]
        tasks = response.get("created_tasks", [])
        if any(not isinstance(task, dict) or not task.get("id") for task in tasks):
            job["phase"] = "uncertain"
            write_json(self.state_path, state)
            raise UncertainSubmission("已提交，但返回的任务缺少 ID，请在站内核对")
        job["task_ids"] = sorted(set(job["task_ids"]) | {task["id"] for task in tasks})
        job["run_ids"] = sorted(set(job["run_ids"]) | {task["team_run_id"] for task in tasks if task.get("team_run_id")})
        if tasks:
            job["phase"] = "waiting"
        elif str(response.get("reply") or "").strip():
            job.update(phase="done", answer=str(response["reply"]))
        else:
            job.update(phase="uncertain", error="提交后没有返回答复或任务 ID")
        write_json(self.state_path, state)

    def _wait(self, state, job):
        deadline = time.monotonic() + self.cfg.wait_timeout
        while time.monotonic() < deadline:
            try:
                if job["run_ids"]:
                    messages = self._messages(job["session_id"])
                    replies = {}
                    for message in messages:
                        meta = message.get("metadata") or {}
                        run_id = meta.get("team_run_id")
                        if run_id in job["run_ids"] and (meta.get("team_progress") or {}).get("phase") == "failed":
                            raise TeamError("成员任务已结束，但负责人汇总失败，请在 StaffDeck 查看并处理")
                        if (message.get("role") == "assistant" and meta.get("team_synthesis") is True
                                and run_id in job["run_ids"] and str(message.get("content") or "").strip()):
                            replies[run_id] = str(message["content"])
                    if set(replies) == set(job["run_ids"]):
                        job.update(phase="done", answer="\n\n".join(replies[r] for r in job["run_ids"]))
                        write_json(self.state_path, state)
                        return job["answer"]
                tasks = []
                for task_id in job["task_ids"]:
                    task = self._request("GET", self._path("/tasks/" + urllib.parse.quote(task_id, safe="")))
                    if not isinstance(task, dict) or task.get("id") != task_id:
                        raise TeamError("任务详情格式不兼容，未确认完成")
                    tasks.append(task)
                attention = [t for t in tasks if t.get("status") in {"cancelled", "failed"}
                             or (t.get("report") or {}).get("needs_input")
                             or (t.get("status") == "escalated" and not job["run_ids"])]
                if attention:
                    details = []
                    for task in attention:
                        report = task.get("report") or {}
                        reason = report.get("full_reply") or report.get("summary") or task.get("status")
                        details.append(f"{task.get('title') or task['id']}：{str(reason)[:800]}")
                    job.update(phase="done", answer="团队任务需要人工处理，尚未形成最终答复：\n" + "\n".join(details) + "\n请在 StaffDeck 团队任务页补充或处理。")
                    write_json(self.state_path, state)
                    return job["answer"]
                if tasks and all(t.get("status") == "done" for t in tasks) and not job["run_ids"]:
                    # 兼容没有自动 team_synthesis 的旧版；仍由项目领导汇总，不拼凑成员回复冒充最终答案。
                    evidence = [{"task_id": t["id"], "title": t.get("title"), "report": t.get("report"), "review": t.get("review")} for t in tasks]
                    prompt = "请仅根据以下已完成任务报告给出面向提问者的最终汇总，不再派发任务；缺失信息请明确说明。\n" + json.dumps(evidence, ensure_ascii=False)
                    job["phase"] = "summarizing"
                    write_json(self.state_path, state)
                    self._submit(state, job, prompt, job["session_id"])
                    if job["phase"] == "done":
                        return job["answer"]
            except (TransportError, LoginRequired) as exc:
                log.warning("等待团队结果：%s", exc)
            time.sleep(self.cfg.poll_interval)
        raise TeamPending("团队仍在运行或暂时无法查询；任务记录已保存，不会重新提交")
