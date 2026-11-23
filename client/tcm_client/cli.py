"""main() for the tcm command: argparse, configuration, dispatch, exit codes.

Exit codes are the contract a caller reads (21c §4): 0 success, 1 the API
refused or could not be reached, 2 the command was used wrongly. Errors
go to stderr so stdout stays parseable even when a call fails.
"""

from __future__ import annotations

import argparse
import os
import sys

from tcm_client import commands
from tcm_client.client import ClientError, TcmClient, UsageError


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tcm",
        description="Read and push test cases through the Test Case Manager API.",
    )
    parser.add_argument("--base-url", help="Override TCM_BASE_URL.")
    parser.add_argument("--token", help="Override TCM_TOKEN.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("whoami", help="Which user and label does the token belong to?").set_defaults(
        func=commands.whoami
    )
    sub.add_parser("teams", help="List the active teams.").set_defaults(func=commands.teams)
    sub.add_parser("types", help="List the active test case types.").set_defaults(
        func=commands.types
    )

    p_folders = sub.add_parser("folders", help="List a team's folders.")
    p_folders.add_argument("--team", required=True, help="Team name, as listed by `tcm teams`.")
    p_folders.set_defaults(func=commands.folders)

    p_get = sub.add_parser("get", help="Read one case back, by id.")
    p_get.add_argument("case_id", type=int, help="The case's numeric id (TC-42 is 42).")
    p_get.set_defaults(func=commands.get_case)

    p_create = sub.add_parser(
        "create-case",
        help="Create, or update by external_id, from a JSON payload on stdin or --file.",
    )
    p_create.add_argument(
        "--file",
        help="Read the payload from this file instead of stdin.",
    )
    p_create.set_defaults(func=commands.create_case)

    p_attach = sub.add_parser("attach", help="Attach a file to a case.")
    p_attach.add_argument("--case", type=int, required=True, help="The case's numeric id.")
    p_attach.add_argument("--file", required=True, help="The file to attach.")
    p_attach.set_defaults(func=commands.attach)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        base_url = args.base_url or os.environ.get("TCM_BASE_URL")
        if not base_url:
            raise UsageError(
                "TCM_BASE_URL is not set. Export the app's address "
                "(e.g. export TCM_BASE_URL=https://tcm.example.com) or pass --base-url."
            )
        token = args.token or os.environ.get("TCM_TOKEN")
        if not token:
            raise UsageError(
                "TCM_TOKEN is not set. Export the token an admin minted for you "
                "(it is a password equivalent — see the README) or pass --token."
            )
        client = TcmClient(base_url, token)
        try:
            args.func(client, args)
        finally:
            client.close()
        return 0
    except UsageError as exc:
        print(f"tcm: {exc}", file=sys.stderr)
        return 2
    except ClientError as exc:
        print(f"tcm: {exc}", file=sys.stderr)
        return 1
