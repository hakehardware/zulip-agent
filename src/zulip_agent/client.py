"""Talking to the one Zulip site: no proxies, no redirects, no other hosts, no TLS key log."""

from __future__ import annotations

import http.client
import json
import os
import re
import signal
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import Message
from types import FrameType
from typing import IO, Any, NoReturn, Protocol

from zulip_agent import __version__, safefs
from zulip_agent.config import Config
from zulip_agent.errors import Refused, ZulipError
from zulip_agent.text import HEADER_CONTROL, clean

MAX_JSON = 10 * 1024 * 1024  # bytes, for any API answer
MAX_FILE = 25 * 1024 * 1024  # bytes, for uploads and downloads
TIMEOUT = 30  # seconds without progress, per request
DOWNLOAD_DEADLINE = 300  # seconds in all, per download
USER_AGENT = f"zulip-agent/{__version__}"
UPLOAD_LINK = re.compile(r"(?:^|(?<=[\s(<\[]))((?:https?://[^\s/()<>]+)?/user_uploads/[^\s()<>\[\]\"']+)", re.M)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: Message, newurl: str
    ) -> NoReturn:
        raise Refused(f"Zulip answered with a redirect ({code}); not followed")


class _Readable(Protocol):
    def read(self, amt: int, /) -> bytes: ...


def tls_context() -> ssl.SSLContext:
    """Python's default verifying context, made without SSLKEYLOGFILE, which it would open at once."""
    saved = os.environ.pop("SSLKEYLOGFILE", None)
    try:
        context = ssl.create_default_context()
    finally:
        if saved is not None:
            os.environ["SSLKEYLOGFILE"] = saved
    return context


_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=tls_context()),
    _NoRedirect,
)


def _read_capped(response: _Readable, cap: int) -> bytes:
    data = response.read(cap + 1)
    if len(data) > cap:
        raise Refused(f"the answer was larger than {cap} bytes; stopped")
    return data


def _origin(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def api(
    cfg: Config,
    method: str,
    path: str,
    params: dict[str, Any] | None = None,
    body: bytes | None = None,
    content_type: str | None = None,
) -> dict[str, Any]:
    """Call Zulip's API on the configured site. Raises ZulipError for any answer but success."""
    url, data = cfg.site + path, body
    if params:
        encoded = urllib.parse.urlencode(params)
        if method == "GET":
            url += "?" + encoded
        else:
            data, content_type = encoded.encode(), "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Authorization", cfg.authorization)
    request.add_header("User-Agent", USER_AGENT)
    if content_type:
        request.add_header("Content-Type", content_type)
    try:
        try:
            with _OPENER.open(request, timeout=TIMEOUT) as response:
                raw, status = _read_capped(response, MAX_JSON), response.status
        except urllib.error.HTTPError as e:  # an error's body is read under the same timeout and cap
            raw, status = _read_capped(e, MAX_JSON), e.code
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise Refused(f"could not reach {cfg.site}: {getattr(e, 'reason', e)}") from None
    try:
        answer = json.loads(raw)
    except (ValueError, RecursionError):  # RecursionError: JSON nested too deep to parse
        raise ZulipError(status, "NOT_JSON", "the answer was not JSON") from None
    if not 200 <= status < 300 or not isinstance(answer, dict) or answer.get("result") != "success":
        details: dict[str, Any] = answer if isinstance(answer, dict) else {}
        raise ZulipError(
            status, clean(details.get("code", "ERROR")), clean(details.get("msg", "")), details.get("retry-after")
        )
    return answer


def get_messages(
    cfg: Config, extra: list[dict[str, Any]], before: int, *, anchor: int | str = "newest", include_anchor: bool = True
) -> dict[str, Any]:
    """Messages narrowed to the channel (by ID) and the extra terms, oldest first."""
    narrow = [{"operator": "channel", "operand": cfg.channel_id}, *extra]
    params: dict[str, Any] = {
        "anchor": anchor,
        "num_before": before,
        "num_after": 0,
        "narrow": json.dumps(narrow),
        "apply_markdown": "false",
        "client_gravatar": "true",
    }
    if not include_anchor:
        params["include_anchor"] = "false"
    return api(cfg, "GET", "/api/v1/messages", params)


def messages_of(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """The answer's messages, or an error: a missing or malformed list must never read as "none"."""
    messages = answer.get("messages")
    if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
        raise ZulipError(200, "UNEXPECTED", "the answer had no list of messages")
    return messages


def in_channel(cfg: Config, message: dict[str, Any]) -> bool:
    return bool(message.get("type") == "stream" and message.get("stream_id") == cfg.channel_id)


def upload_links(cfg: Config, content: str) -> list[tuple[str, str]]:
    """(realm, quoted path) for each upload on this site linked in the text, in order, once each."""
    found: list[tuple[str, str]] = []
    for link in UPLOAD_LINK.findall(content):
        parts = upload_parts(cfg, link)
        if parts and parts not in found:
            found.append(parts)
    return found


def upload_parts(cfg: Config, link: str) -> tuple[str, str] | None:
    """(realm, quoted path) for an upload link on this site, or None for anything else."""
    parts = urllib.parse.urlsplit(link)
    if (parts.scheme or parts.netloc) and _origin(link) != cfg.site:
        return None
    if parts.query or parts.fragment:
        return None
    match = re.fullmatch(r"/user_uploads/(\d+)/(.+)", parts.path)
    if not match:
        return None
    pieces = urllib.parse.unquote(match.group(2)).split("/")
    if any(p in ("", ".", "..") or "\\" in p or HEADER_CONTROL.search(p) for p in pieces):
        return None
    return match.group(1), "/".join(urllib.parse.quote(p, safe="") for p in pieces)


def temporary_download_url(cfg: Config, realm: str, quoted_path: str) -> str:
    link = api(cfg, "GET", f"/api/v1/user_uploads/{realm}/{quoted_path}").get("url")
    if not isinstance(link, str):
        raise ZulipError(200, "UNEXPECTED", "no temporary download link in the answer")
    url = urllib.parse.urljoin(cfg.site + "/", link)
    if _origin(url) != cfg.site:
        raise Refused("Zulip pointed the download at another host; not fetched")
    return url


@contextmanager
def _deadline(seconds: float, message: str) -> Iterator[None]:
    """Stop whatever is running, even a read in progress, once `seconds` have passed in all."""
    if not hasattr(signal, "SIGALRM") or threading.current_thread() is not threading.main_thread():
        yield  # no timer signal here: the per-request TIMEOUT still applies
        return

    def expire(signum: int, frame: FrameType | None) -> NoReturn:
        raise Refused(message)

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def download(url: str, out_fd: int) -> int:
    """Stream a file into out_fd under the size cap and deadline; refuse anything incomplete."""
    with _deadline(DOWNLOAD_DEADLINE, f"the download took over {DOWNLOAD_DEADLINE} s; not saved"):
        return _download(url, out_fd)


def _download(url: str, out_fd: int) -> int:
    request = urllib.request.Request(url, method="GET")
    request.add_header("User-Agent", USER_AGENT)
    size = 0
    too_big = f"the file is larger than {MAX_FILE // (1024 * 1024)} MB; not saved"
    try:
        response = _OPENER.open(request, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        raise ZulipError(e.code, "DOWNLOAD_FAILED", "the file could not be downloaded") from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise Refused(f"could not download: {getattr(e, 'reason', e)}") from None
    with response:
        if response.status != 200 or response.headers.get("Content-Range"):
            raise Refused(f"the download answered {response.status}, not the whole file; not saved")
        length = response.headers.get("Content-Length")
        declared = int(length) if length and length.isdigit() else None
        if declared is not None and declared > MAX_FILE:
            raise Refused(too_big)
        try:
            while chunk := response.read(65536):
                size += len(chunk)
                if size > MAX_FILE:
                    raise Refused(too_big)
                safefs.write_all(out_fd, chunk)
        except (http.client.IncompleteRead, OSError):
            raise Refused("the download stopped early; not saved") from None
    if declared is not None and size != declared:
        raise Refused("the download stopped early; not saved")
    return size
