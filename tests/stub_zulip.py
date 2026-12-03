"""A small stand-in for the parts of Zulip's API that zulip-agent uses. Test use only."""

from __future__ import annotations

import base64
import contextlib
import json
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "TestkeyTestkeyTestkeyTestkey0001"
OTHER_KEY = "TestkeyTestkeyTestkeyTestkey0002"
HUMAN_KEY = "TestkeyTestkeyTestkeyTestkey0003"
BOT = "builder-bot@chat.test"
OTHER_BOT = "director-bot@chat.test"
HUMAN = "operator@chat.test"


class State:
    def __init__(self):
        self.users = {
            BOT: {"key": KEY, "is_bot": True, "user_id": 10, "full_name": "builder"},
            OTHER_BOT: {"key": OTHER_KEY, "is_bot": True, "user_id": 11, "full_name": "director"},
            HUMAN: {"key": HUMAN_KEY, "is_bot": False, "user_id": 1, "full_name": "Operator"},
        }
        self.channels = {"agents": 7, "random": 8, "8": 9}  # a channel named "8" whose ID is 9
        self.messages: list[dict] = []
        self.uploads: dict[str, bytes] = {}
        self.requests: list[dict] = []
        self.redirect_me = False
        self.foreign_temp_url = False
        self.echo_auth_in_errors = False
        self.short_download = False
        self.name_holds_key = False  # a successful answer that repeats the key
        self.bad_user_id = False  # a field that won't parse, holding the key
        self.error_says_success = False  # an HTTP error whose body claims success
        self.forged_retry_after = False  # a retry-after that tries to add a line
        self.drip = False  # a download that trickles one byte at a time
        self.partial_content = False  # a download answered 206 with only part of the file
        self.no_messages_field = False  # a message search answered with no "messages" list
        self.wrong_email = False  # "who am I" answered for a different account
        self.deep_json = False  # an answer nested too deep to parse
        self.endless_download = False  # a download with no declared length that runs past the cap
        self.next_id = 100

    def add(self, sender: str, channel: str, topic: str, content: str, mentions=()) -> int:
        u = self.users[sender]
        mentions = set(mentions) | {x["user_id"] for x in self.users.values() if f"@**{x['full_name']}**" in content}
        self.next_id += 1
        self.messages.append(
            {
                "id": self.next_id,
                "sender_email": sender,
                "sender_full_name": u["full_name"],
                "sender_id": u["user_id"],
                "timestamp": int(time.time()),
                "subject": topic,
                "content": content,
                "type": "stream",
                "display_recipient": channel,
                "stream_id": self.channels[channel],
                "mentioned": set(mentions),
            }
        )
        return self.next_id


class Handler(BaseHTTPRequestHandler):
    state: State = None  # set by start()

    def log_message(self, *args):
        pass

    def _user(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return None
        email, _, key = base64.b64decode(header[6:]).decode().partition(":")
        u = self.state.users.get(email)
        return (email, u) if u and u["key"] == key else None

    def _send(self, status: int, payload, raw: bytes | None = None, headers=None, claim: int | None = None):
        body = raw if raw is not None else json.dumps(payload).encode()
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(claim if claim is not None else len(body)))
        if claim is not None:
            self.close_connection = True
        self.end_headers()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(body)  # the client may stop reading, as the size cap means it should

    def _drip(self, data: bytes):
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            for i in range(len(data)):
                self.wfile.write(data[i : i + 1])
                self.wfile.flush()
                time.sleep(0.2)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _endless(self):
        self.send_response(200)  # HTTP/1.0 with no Content-Length: the body runs until the server closes
        self.end_headers()
        chunk = b"\0" * 65536
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            for _ in range(27 * 16):  # 27 MB, past the 25 MB cap
                self.wfile.write(chunk)

    def _ok(self, **kw):
        self._send(200, {"result": "success", "msg": "", **kw})

    def _err(self, status, code, msg):
        if self.state.forged_retry_after:
            return self._send(
                429,
                {
                    "result": "error",
                    "code": "RATE_LIMIT_HIT",
                    "msg": "slow down",
                    "retry-after": "1\nzulip-agent: forged line",
                },
            )
        if self.state.echo_auth_in_errors:  # a misbehaving server repeating what it was sent
            auth = self.headers.get("Authorization", "")
            msg = f"{msg} (you sent {auth} = {base64.b64decode(auth[6:] or b'').decode(errors='replace')})"
        self._send(status, {"result": "error", "code": code, "msg": msg})

    def _record(self, method, params, body=b""):
        self.state.requests.append(
            {
                "method": method,
                "path": urllib.parse.urlsplit(self.path).path,
                "params": params,
                "body": body,
                "auth": self.headers.get("Authorization", ""),
            }
        )

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
        self._record("GET", params)
        path = parts.path
        m = re.fullmatch(r"/user_uploads/temporary/(\w+)", path)
        if m:  # no sign-in needed for a temporary link
            data = self.state.uploads.get(m.group(1))
            if data is None:
                return self._err(404, "NOT_FOUND", "no")
            if self.state.drip:
                return self._drip(data)
            if self.state.endless_download:
                return self._endless()
            if self.state.partial_content:
                half = data[: len(data) // 2]
                headers = {"Content-Range": f"bytes 0-{len(half) - 1}/{len(data)}"}
                return self._send(206, None, raw=half, headers=headers)
            if self.state.short_download:
                return self._send(200, None, raw=data, claim=len(data) + 100)
            return self._send(200, None, raw=data)
        if self.state.redirect_me:
            return self._send(302, None, raw=b"", headers={"Location": "https://elsewhere.test/"})
        who = self._user()
        if not who:
            return self._err(401, "INVALID_API_KEY", "Invalid API key")
        email, user = who
        if path == "/api/v1/users/me":
            if self.state.deep_json:
                return self._send(200, None, raw=b"[" * 100000 + b"]" * 100000)
            if self.state.wrong_email:
                email = OTHER_BOT
            if self.state.forged_retry_after:
                return self._err(429, "RATE_LIMIT_HIT", "slow down")
            if self.state.error_says_success:
                return self._send(
                    500,
                    {"result": "success", "msg": "", "email": email, "user_id": 10, "full_name": "x", "is_bot": True},
                )
            name, uid = user["full_name"], user["user_id"]
            if self.state.name_holds_key:
                name = f"{name} {self.headers['Authorization']} {user['key']}"
            if self.state.bad_user_id:
                uid = user["key"]
            return self._ok(email=email, user_id=uid, full_name=name, is_bot=user["is_bot"])
        if path == "/api/v1/get_stream_id":
            wanted = (params.get("stream") or "").lower()  # Zulip matches channel names without case
            cid = next((i for n, i in self.state.channels.items() if n.lower() == wanted), None)
            return self._ok(stream_id=cid) if cid else self._err(400, "BAD_REQUEST", "Invalid channel name")
        m = re.fullmatch(r"/api/v1/users/me/(\d+)/topics", path)
        if m:
            cname = next(n for n, i in self.state.channels.items() if i == int(m.group(1)))
            topics = {}
            for msg in self.state.messages:
                if msg["display_recipient"] == cname:
                    topics[msg["subject"]] = max(topics.get(msg["subject"], 0), msg["id"])
            return self._ok(topics=[{"name": n, "max_id": i} for n, i in sorted(topics.items(), key=lambda x: -x[1])])
        if path == "/api/v1/messages":
            if self.state.no_messages_field:
                return self._ok(found_oldest=True, found_newest=True)
            narrow = json.loads(params.get("narrow", "[]"))
            out = [x for x in self.state.messages if self._matches(x, narrow, user)]
            before, after = int(params.get("num_before", 0)), int(params.get("num_after", 0))
            anchor = params.get("anchor")
            if anchor == "newest":
                older, at, newer = out, [], []
            else:
                a, inc = int(anchor), params.get("include_anchor", "true") == "true"
                older = [x for x in out if x["id"] < a]
                at = [x for x in out if x["id"] == a and inc]
                newer = [x for x in out if x["id"] > a]
            found_oldest = len(older) <= before
            out = (older[-before:] if before else []) + at + newer[:after]
            return self._ok(messages=[self._public(x) for x in out], found_oldest=found_oldest, found_newest=True)
        m = re.fullmatch(r"/api/v1/messages/(\d+)", path)
        if m:
            msg = next((x for x in self.state.messages if x["id"] == int(m.group(1))), None)
            return self._ok(message=self._public(msg)) if msg else self._err(400, "BAD_REQUEST", "Invalid message")
        m = re.fullmatch(r"/api/v1/user_uploads/(\d+)/(.+)", path)
        if m:
            token = urllib.parse.unquote(m.group(2)).replace("/", "_").replace(".", "_").replace("-", "_")
            if token not in self.state.uploads:
                return self._err(404, "NOT_FOUND", "no such file")
            host = "https://elsewhere.test" if self.state.foreign_temp_url else ""
            return self._ok(url=f"{host}/user_uploads/temporary/{token}")
        return self._err(404, "NOT_FOUND", "no route")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        path = urllib.parse.urlsplit(self.path).path
        ctype = self.headers.get("Content-Type", "")
        params = (
            {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("latin-1")).items()}
            if ctype.startswith("application/x-www-form-urlencoded")
            else {}
        )
        self._record("POST", params, body)
        who = self._user()
        if not who:
            return self._err(401, "INVALID_API_KEY", "Invalid API key")
        email, _ = who
        if path == "/api/v1/messages":
            to = params.get("to", "")
            # Like Zulip: a `to` made of digits is a channel ID, anything else a name.
            name = (
                next((n for n, i in self.state.channels.items() if str(i) == to), None)
                if to.isdigit()
                else (to if to in self.state.channels else None)
            )
            if name is None:
                return self._err(400, "BAD_REQUEST", "Invalid channel")
            mid = self.state.add(email, name, params["topic"], params["content"])
            return self._ok(id=mid)
        if path == "/api/v1/user_uploads":
            m = re.search(rb'filename="([^"]*)"\r\n.*?\r\n\r\n(.*)\r\n--', body, re.S)
            name, data = m.group(1).decode(), m.group(2)
            rest = f"ab/cd/{name}"
            token = rest.replace("/", "_").replace(".", "_").replace("-", "_")
            self.state.uploads[token] = data
            return self._ok(url=f"/user_uploads/2/{rest}", uri=f"/user_uploads/2/{rest}", filename=name)
        return self._err(404, "NOT_FOUND", "no route")

    def _matches(self, msg, narrow, user):
        for term in narrow:
            op, val = term["operator"], term["operand"]
            if op in ("channel", "stream") and val not in (msg["display_recipient"], msg["stream_id"]):
                return False
            if op == "id" and msg["id"] != int(val):
                return False
            if op == "topic" and msg["subject"].lower() != str(val).lower():  # as Zulip: no case
                return False
            if op == "is" and val == "mentioned" and user["user_id"] not in msg["mentioned"]:
                return False
            if op == "sender" and msg["sender_email"] != val:
                return False
        return True

    @staticmethod
    def _public(msg):
        return {k: v for k, v in msg.items() if k != "mentioned"}


def start() -> tuple[ThreadingHTTPServer, State, str]:
    state = State()
    handler = type("H", (Handler,), {"state": state})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state, f"http://127.0.0.1:{server.server_address[1]}"
