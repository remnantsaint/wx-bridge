"""读取配置，只读查询 StaffDeck 数字员工名称与 Agent ID。

用法：python list_agents.py [--config config.json] [--json]
无需登录微信，也无需预先填写 agent_id；HTTPS 校验依赖 truststore。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from staffdeck_client import StaffDeckClient, StaffDeckConfig, StaffDeckError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='列出当前 StaffDeck API 密钥可访问的数字员工和 Agent ID')
    parser.add_argument('--config', type=Path, default=Path(__file__).resolve().with_name('config.json'),
                        help='配置文件路径（默认使用脚本目录下的 config.json）')
    parser.add_argument('--json', action='store_true', help='输出便于复制和处理的 JSON，不包含密钥')
    args = parser.parse_args(argv)
    key = ''
    try:
        config = json.loads(args.config.read_text(encoding='utf-8-sig'))
        sd = config.get('staffdeck') or {}
        base_url = str(sd.get('base_url') or '').rstrip('/')
        key = str(sd.get('api_key') or '')
        current = str(sd.get('agent_id') or '')
        if not base_url or not key:
            raise ValueError('请先在配置的 staffdeck 中填写 base_url 和 api_key；agent_id 可以留空')
        client = StaffDeckClient(StaffDeckConfig(base_url, key, current))
        agents = client.list_agents()
        rows = [{
            'name': str(agent.get('name') or '未命名'),
            'agent_id': str(agent.get('id') or agent.get('agent_id')),
            'status': str(agent.get('status') or '未提供'),
            'current': str(agent.get('id') or agent.get('agent_id')) == current,
        } for agent in agents]
    except (OSError, ValueError, TypeError, AttributeError, StaffDeckError) as exc:
        message = str(exc).replace(key, '[密钥已隐藏]') if key else str(exc)
        print(f'查询失败：{message}', file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(f'API：{base_url}')
    print(f'当前密钥可访问 {len(rows)} 个数字员工（* 表示配置中当前使用的员工）\n')
    for row in rows:
        name = ' '.join(row['name'].split())
        print(f"{'*' if row['current'] else '-'} {name}")
        print(f"  Agent ID：{row['agent_id']}")
        print(f"  状态：{row['status']}\n")
    if current and not any(row['current'] for row in rows):
        print(f'注意：当前配置的 {current} 未出现在本次可访问列表中。')
    print('列表范围取决于密钥权限，不一定包含网站上的全部员工。此脚本不会修改配置。')
    return 0


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    raise SystemExit(main())
