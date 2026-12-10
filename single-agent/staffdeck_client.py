r"""StaffDeck 开放 API 客户端（通过 truststore 使用系统原生证书校验）。

对应文档：StaffDeck 数字员工开放 API v1
  POST /agents/{agent_id}/sessions        建/复用持续会话
  POST /agents/{agent_id}/runs            发起 Run（202 + Job）
  GET  /runs/{run_id}                     查状态
  GET  /runs/{run_id}/result              取结果

用法：
    sd = StaffDeckClient(base_url=..., api_key=..., agent_id=...)
    reply = sd.chat("帮我查一下报销标准", session_key="wechat-group-123", user_key="wxid_abc")
"""

from __future__ import annotations

import json
import hashlib
import ssl
import time
import urllib.error
import urllib.request
import urllib.parse
from dataclasses import dataclass


class StaffDeckError(RuntimeError):
    pass


@dataclass
class StaffDeckConfig:
    base_url: str          # 例如 https://staffdeck.example.com/api/v1
    api_key: str           # sd_live_xxx
    agent_id: str

    @classmethod
    def from_dict(cls, d: dict) -> "StaffDeckConfig":
        return cls(
            base_url=str(d["base_url"]).rstrip("/"),
            api_key=d["api_key"],
            agent_id=d["agent_id"],
        )


class StaffDeckClient:
    def __init__(self, cfg: StaffDeckConfig, timeout: float = 30.0):
        self.cfg = cfg
        self.timeout = timeout
        try:
            import truststore
        except ImportError as exc:
            raise StaffDeckError(
                r"缺少证书校验依赖 truststore，请在项目目录执行 "
                r".\.venv\Scripts\python.exe -m pip install -r requirements.txt"
            ) from exc
        # Windows 使用 CryptoAPI 构建和验证证书链，可补取缺少的中间证书。
        # 只给本客户端使用，不全局替换 ssl，也不关闭证书或域名验证。
        self.ssl_context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    # ---------- 底层 ----------

    def _request(self, method: str, path: str, body: dict | None = None,
                 headers: dict | None = None) -> tuple[int, dict]:
        url = f"{self.cfg.base_url}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.cfg.api_key}")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.ssl_context) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {"raw": raw[:500].decode("utf-8", "replace")}
            raise StaffDeckError(f"{method} {path}: {e.code} {payload.get('code') or payload.get('title')}: "
                                 f"{payload.get('detail') or payload}") from e
        except urllib.error.URLError as e:
            raise StaffDeckError(f"连接失败: {e.reason}") from e

    # ---------- 业务 ----------

    def list_agents(self) -> list[dict]:
        """列出当前密钥可访问的员工，自动读取分页；不要求预先知道 agent_id。"""
        agents = []
        cursor = None
        cursors = set()
        while True:
            path = '/agents'
            if cursor is not None:
                path += '?' + urllib.parse.urlencode({'cursor': cursor})
            _, payload = self._request('GET', path)
            if isinstance(payload, list):
                rows, next_cursor = payload, None
            elif isinstance(payload, dict) and isinstance(payload.get('data'), list):
                rows, next_cursor = payload['data'], payload.get('next_cursor')
            else:
                raise StaffDeckError('员工列表返回格式不符合预期，请检查 API 地址是否包含 /api/v1')
            if not all(isinstance(row, dict) and (row.get('id') or row.get('agent_id')) for row in rows):
                raise StaffDeckError('员工列表中存在缺少 Agent ID 的记录')
            agents.extend(rows)
            if next_cursor is None or next_cursor == '':
                return agents
            cursor = str(next_cursor)
            if cursor in cursors:
                raise StaffDeckError('员工列表分页游标重复，已停止查询')
            cursors.add(cursor)

    def ensure_session(self, session_key: str, user_key: str, title: str = "") -> str:
        """按 session_key 幂等建会话；同一个 key 反复调用返回同一个 session id。

        session_key 由桥接层按群和成员生成；user_key 是稳定的微信 ID。
        昵称和群名只用于标题。完整请求体参与幂等键，改名不会触发旧键冲突。
        """
        body = {
            "external_session_id": session_key,
            "external_user_id": user_key,
            "title": title or session_key,
            "metadata": {"channel": "wechat-group"},
        }
        fingerprint = hashlib.sha256(json.dumps(
            [self.cfg.agent_id, body], sort_keys=True, ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")).hexdigest()
        _, data = self._request(
            "POST",
            f"/agents/{self.cfg.agent_id}/sessions",
            body,
            headers={"Idempotency-Key": f"sess-v3-{fingerprint}"},
        )
        sid = data.get("id") or data.get("session_id")
        if not sid:
            raise StaffDeckError(f"建会话没拿到 id: {data}")
        return str(sid)

    def run(self, text: str, session_id: str | None, idem_key: str) -> dict:
        """发起一次 Run 并轮询到结束。返回 result dict。"""
        body = {"input": text, "session_mode": "stateful" if session_id else "stateless"}
        if session_id:
            body["session_id"] = session_id
        status, job = self._request(
            "POST", f"/agents/{self.cfg.agent_id}/runs", body,
            headers={"Idempotency-Key": idem_key},
        )
        run_id = job.get("id")
        if not run_id:
            raise StaffDeckError(f"发起 Run 没拿到 id: {job}")

        # 202 表示异步；少数实现可能直接返回结果
        if status == 200 and job.get("reply"):
            return job

        deadline = time.time() + 120
        delay = 0.5
        while time.time() < deadline:
            _, state = self._request("GET", f"/runs/{run_id}")
            st = state.get("status")
            if st in ("succeeded", "failed", "cancelled"):
                if st != "succeeded":
                    raise StaffDeckError(f"Run {st}: {state.get('error') or state}")
                _, result = self._request("GET", f"/runs/{run_id}/result")
                return result
            if st == "awaiting_input":
                raise StaffDeckError("数字员工在等人工补充信息，当前链路暂不处理")
            time.sleep(delay)
            delay = min(delay * 1.6, 3.0)
        raise StaffDeckError("Run 超时（120s）")

    def chat(self, text: str, session_key: str, user_key: str,
             title: str = "", idem_key: str | None = None) -> str:
        sid = self.ensure_session(session_key, user_key, title)
        result = self.run(text, sid, idem_key or f"run-{session_key}-{int(time.time()*1000)}")
        reply = result.get("reply")
        if not reply:
            raise StaffDeckError(f"结果里没有 reply: {result}")
        return str(reply)
