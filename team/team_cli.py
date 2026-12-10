"""登录及查询团队。密码/Token 仅交互输入。"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from team_client import ROOT, TeamClient, TeamConfig, TeamError, read_json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["login", "teams"])
    parser.add_argument("--config", type=Path, default=ROOT / "config.json")
    parser.add_argument("--import-token", action="store_true", help="交互粘贴网页登录 Token，不回显")
    args = parser.parse_args(argv)
    try:
        raw = read_json(args.config)
        if not isinstance(raw, dict) or not isinstance(raw.get("staffdeck"), dict):
            raise TeamError("请先运行 setup.bat，再在 config.json 填写网站根地址")
        cfg = TeamConfig.from_dict(raw["staffdeck"])
        client = TeamClient(cfg, ROOT)
        if args.command == "login":
            if args.import_token:
                user = client.import_token(getpass.getpass("网页访问令牌（隐藏输入）："))
            else:
                saved = read_json(client.auth_path, {})
                previous_tenant = (saved.get("user") or {}).get("tenant_id", "") if saved.get("base_url") == cfg.base_url else ""
                tenant = cfg.tenant_id or previous_tenant or input("租户 tenant_id（管理员提供或从网页登录请求查看）：").strip()
                username = input("StaffDeck 登录用户名：").strip()
                user = client.login(tenant, username, getpass.getpass("StaffDeck 登录密码（隐藏输入）："))
            print(f"登录成功：{user.get('username') or user['id']}；租户：{user['tenant_id']}")
            print("访问令牌保存在本项目 out/auth.json；不会输出 Token 或保存密码。")
            return 0
        user = client.me()
        if args.command == "teams":
            rows = client.teams()
            print(f"账号 {user.get('username') or user['id']} 可读取 {len(rows)} 个团队：")
            for row in rows:
                leader = next((m for m in row.get("members", []) if m.get("role") == "leader"), {})
                print(f"{row.get('name') or '未命名'} | team_id={row.get('id')} | 项目领导={leader.get('agent_name') or leader.get('agent_id') or '未设置'}")
            print("将目标 team_id 填入 config.json；能读取团队不等于已验证全部成员执行权限。")
        return 0
    except (TeamError, OSError, ValueError, TypeError) as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已退出。")
        return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
