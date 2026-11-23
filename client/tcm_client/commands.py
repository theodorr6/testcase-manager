"""One function per command (21c §3), dispatched by cli.py.

Every function is thin on purpose: the request a command builds should be
obvious from here, and the error rules live in client.py.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from tcm_client.client import TcmClient, UsageError


def _print_json(data: Any) -> None:
    # The one output rule (21c §4): success is JSON on stdout, always.
    print(json.dumps(data, indent=2, ensure_ascii=False))


def whoami(client: TcmClient, args: Any) -> None:
    _print_json(client.get("/api/me"))


def teams(client: TcmClient, args: Any) -> None:
    _print_json(client.get("/api/teams"))


def types(client: TcmClient, args: Any) -> None:
    _print_json(client.get("/api/types"))


def folders(client: TcmClient, args: Any) -> None:
    _print_json(client.get("/api/folders", params={"team": args.team}))


def get_case(client: TcmClient, args: Any) -> None:
    _print_json(client.get(f"/api/test-cases/{args.case_id}"))


def create_case(client: TcmClient, args: Any) -> None:
    text, source = _read_payload(args.file)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise UsageError(f"{source} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        # An array of steps is a plausible mistake; failing here names it
        # instead of waiting for the API's 422.
        raise UsageError(
            f"{source} must be a JSON object, like "
            '{"external_id": "...", "name": "...", "team": "...", "steps": [...]}'
        )
    _print_json(client.post_json("/api/test-cases", payload))


def _read_payload(file_path: str | None) -> tuple[str, str]:
    """The payload text and a name for it in error messages."""
    if file_path is not None:
        try:
            with open(file_path, encoding="utf-8") as handle:
                return handle.read(), f"--file {file_path}"
        except OSError as exc:
            raise UsageError(f"could not read {file_path}: {exc.strerror or exc}") from exc
    if sys.stdin.isatty():
        # Fail now, showing both forms (21c §3): a program that silently
        # waits on stdin looks hung.
        raise UsageError(
            "no payload given. Pipe JSON on stdin:\n"
            "  tcm create-case <<'EOF'\n"
            '  {"external_id": "...", "name": "...", "team": "...", "steps": [...]}\n'
            "  EOF\n"
            "or save it first and use: tcm create-case --file PAYLOAD.json"
        )
    return sys.stdin.read(), "stdin"


def attach(client: TcmClient, args: Any) -> None:
    if not os.path.isfile(args.file):
        raise UsageError(f"--file {args.file} is not an existing file.")
    _print_json(client.post_file(f"/api/test-cases/{args.case}/attachments", args.file))
