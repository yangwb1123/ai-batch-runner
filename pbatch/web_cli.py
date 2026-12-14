"""Thin local Web entry point over the existing operations task projection."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from . import config
from .web_token import checked_token, default_credential, read_credential


def _credential(filename: str) -> tuple[str, Path | None]:
    if filename:
        path = Path(filename).expanduser()
        return read_credential(path), path
    token = os.environ.get('PBATCH_OPS_TOKEN', '').strip()
    if token:
        return checked_token(token), None
    configured = os.environ.get('PBATCH_OPS_TOKEN_FILE', '').strip()
    if configured:
        path = Path(configured).expanduser()
        return read_credential(path), path
    return default_credential()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='abr web', description='查看已有任务；显式 --control 管理当前服务持有的工作区会话。')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8731)
    parser.add_argument('--token-file', default='', help='已有的私有访问令牌文件；未提供时安全创建用户级令牌')
    parser.add_argument('--tls-cert', default='')
    parser.add_argument('--tls-key', default='')
    parser.add_argument('--control', action='store_true', help='启用固定当前工作区的受管会话；不会接管历史进程')
    parser.add_argument('--public-origin', default='', help='远程控制要求明确的 HTTPS 源，必须匹配服务端 TLS')
    parser.add_argument('--agent', default=config.AGENT_BIN, help='受管会话的 CLI 程序，仅由服务端固定')
    parser.add_argument('--model', default=config.AGENT_DEFAULT_MODEL)
    parser.add_argument('--provider', default='')
    parser.add_argument('--runtime', default='auto', choices=('auto','pi','pi-rpc','codex','codex-exec','legacy'))
    parser.add_argument('--control-timeout', type=int, default=900)
    parser.add_argument('--max-sessions', type=int, choices=range(1, 9), default=4)
    return parser


def web_main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535 or not 1 <= args.control_timeout <= 86400:
        parser.error('port must be 0..65535 and control timeout must be 1..86400 seconds')
    if args.public_origin and not args.control:
        parser.error('--public-origin requires --control')
    try:
        token, path = _credential(args.token_file)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if path is not None:
        print(f'Web 访问令牌文件：{path}（内容保密；在页面访问令牌框输入）', flush=True)
    from .ops_serve import serve_main
    values = ['--global', '--include-current', f'--host={args.host}', f'--port={args.port}',
              f'--tls-cert={args.tls_cert}', f'--tls-key={args.tls_key}']
    if args.control:
        values.extend([f'--agent={args.agent}', f'--model={args.model}', f'--provider={args.provider}',
                       f'--runtime={args.runtime}', f'--control-timeout={args.control_timeout}',
                       f'--max-sessions={args.max_sessions}'])
        return serve_main(values, access_token=token, workspace_control=True, public_origin=args.public_origin)
    return serve_main(values, access_token=token)
