"""HTTP, auth and error handling for the tcm client.

This package copies nothing from ``app`` (21c §1): it installs on laptops
that do not have the server's dependencies, and being unable to point it at
a local database by accident should hold by construction. The request and
response shapes are the ones 21b actually built — recorded in the 21b
progress.md entry, not 21b's task file.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

# Explicit, on purpose (21c §2): an upload on a slow connection must not
# die on a library default.
DEFAULT_TIMEOUT_SECONDS = 30.0


class ClientError(Exception):
    """The API refused the request, or could not be reached: exit code 1."""


class UsageError(Exception):
    """The command was used wrongly, or a setting is missing: exit code 2."""


class TcmClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url
        # TLS is always verified. TCM_CA_BUNDLE adds a CA file for the
        # self-signed or internal-CA case; there is deliberately no flag to
        # turn verification off — the one person who would use it does so
        # once, on the practice VM, and then keeps using it (21c §2).
        ca_bundle = os.environ.get("TCM_CA_BUNDLE")
        # Kept on self as well: httpx does not expose the configured value,
        # and the contract "verification is always on" should be assertable.
        self.verify = ca_bundle if ca_bundle else True
        self._http = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=DEFAULT_TIMEOUT_SECONDS,
            verify=self.verify,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def get(self, path: str, params: dict[str, str] | None = None) -> Any:
        return self._call("GET", path, params=params)

    def post_json(self, path: str, payload: dict[str, Any]) -> Any:
        return self._call("POST", path, json=payload)

    def post_file(self, path: str, file_path: str, field: str = "file") -> Any:
        # One file per call, multipart field ``file`` — the API's shape (21b §6).
        # The basename, not the path: httpx takes the first tuple element as
        # the filename verbatim, and the server would store the full local
        # path as the original name.
        with open(file_path, "rb") as handle:
            return self._call("POST", path, files={field: (os.path.basename(file_path), handle)})

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            # The usual causes are TCM_BASE_URL being wrong or a VPN being
            # off, so the message names the URL it tried (21c §4).
            raise ClientError(
                f"could not reach {self.base_url} ({exc}). Check that "
                "TCM_BASE_URL points at the app and that your VPN is connected."
            ) from exc
        if response.status_code == 401:
            # Its own wording, not the API's (21c §4): the API's shared 401
            # detail exists so it cannot reveal WHICH tokens exist; the
            # client can be more specific, because the audience is the owner.
            raise ClientError("token rejected: check TCM_TOKEN, or whether it has been revoked")
        if response.status_code >= 400:
            raise ClientError(_describe_failure(response))
        try:
            return response.json()
        except ValueError as exc:
            raise ClientError(
                f"the server answered HTTP {response.status_code} with a non-JSON body."
            ) from exc


def _describe_failure(response: httpx.Response) -> str:
    """Surface the API's own message: 21b's 400s name the valid options,
    and that text is what lets a caller — often a model — correct itself
    (21c §4)."""
    try:
        body = response.json()
    except ValueError:
        return f"the server answered HTTP {response.status_code}."
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        # FastAPI's default 422 shape: a list of {loc, msg, type}.
        messages = [
            str(item.get("msg", item))
            for item in detail
            if isinstance(item, dict) and item.get("msg")
        ]
        if messages:
            return "the server rejected the payload: " + "; ".join(messages)
    return f"the server answered HTTP {response.status_code}."
