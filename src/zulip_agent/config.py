"""The key file: where it is, what it holds, and how it is read and written."""

from __future__ import annotations

import base64
import configparser
import os
import re
import urllib.parse

from zulip_agent.errors import Refused, remember_secret
from zulip_agent.safefs import NOFOLLOW, NONBLOCK, check_fd, opened_dir, remove_quietly, write_all, write_new_file
from zulip_agent.text import HEADER_CONTROL

DEFAULT_CHANNEL = "agents"
DEFAULT_RC = "~/.config/zulip-agent/zuliprc"
KEY_RE = re.compile(r"[A-Za-z0-9]{16,64}")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+")
_MAX_RC = 65536


def rc_path() -> str:
    return os.path.expanduser(os.environ.get("ZULIP_AGENT_RC") or DEFAULT_RC)


def check_site(site: str) -> str:
    """Return the origin, or refuse: HTTPS only; plain HTTP only to 127.0.0.1, for tests."""
    parts = urllib.parse.urlsplit(site.strip())
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise Refused("the site must be a bare origin such as https://chat.example.com")
    secure = parts.scheme == "https" and parts.hostname
    local_test = parts.scheme == "http" and parts.hostname == "127.0.0.1"
    if not (secure or local_test):
        raise Refused("the site must use https (plain http is allowed only to 127.0.0.1)")
    return f"{parts.scheme}://{parts.netloc}"


def check_channel(name: str) -> str:
    name = name.strip()
    if not name or len(name) > 60 or HEADER_CONTROL.search(name):
        raise Refused("the channel name must be 1 to 60 characters on one line")
    return name


def check_email(email: str) -> str:
    email = email.strip()
    if not EMAIL_RE.fullmatch(email):
        raise Refused("that doesn't look like a bot's email")
    return email


def check_key(key: str) -> str:
    if not KEY_RE.fullmatch(key):
        raise Refused("that isn't shaped like a Zulip API key; nothing was saved")
    return key


class Config:
    """One bot on one site, limited to one channel."""

    def __init__(self, email: str, key: str, site: str, channel: str, channel_id: int | None = None) -> None:
        self.email = check_email(email)
        self.site = check_site(site)
        self.channel = check_channel(channel)
        self.channel_id = channel_id
        self.key_file: tuple[int, int] | None = None  # (device, inode) of the key file it was loaded from
        self._key = check_key(key)
        token = base64.b64encode(f"{self.email}:{self._key}".encode()).decode()
        self._authorization = f"Basic {token}"
        remember_secret(self._key, token)

    @property
    def authorization(self) -> str:
        return self._authorization

    def serialize(self) -> str:
        return (
            f"[api]\nemail={self.email}\nkey={self._key}\nsite={self.site}\n\n"
            f"[zulip-agent]\nchannel={self.channel}\nchannel_id={self.channel_id}\n"
        )

    def __repr__(self) -> str:  # never shows the key
        return f"Config(email={self.email!r}, site={self.site!r}, channel={self.channel!r})"


def load_config() -> Config:
    path = rc_path()
    folder, name = os.path.split(path)
    with opened_dir(folder, "the key file's folder") as dir_fd:
        try:
            fd = os.open(name, os.O_RDONLY | NOFOLLOW | NONBLOCK, dir_fd=dir_fd)
        except FileNotFoundError:
            raise Refused(f"no key file at {path}; run: zulip-agent setup BOT_EMAIL --site URL") from None
        except OSError:
            raise Refused(f"can't open the key file; a link isn't allowed: {path}") from None
    with os.fdopen(fd, "rb") as f:
        check_fd(f.fileno(), "the key file", want_dir=False)
        st = os.fstat(f.fileno())
        raw = f.read(_MAX_RC + 1)
    if len(raw) > _MAX_RC:
        raise Refused(f"the key file is larger than {_MAX_RC} bytes; run setup again: {path}")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(raw.decode("utf-8"))
        api = parser["api"]
        own = parser["zulip-agent"]
        cfg = Config(api["email"], api["key"].strip(), api["site"], own["channel"], int(own["channel_id"]))
    except (configparser.Error, UnicodeDecodeError, KeyError, ValueError, Refused):
        # A fixed message: a parser's own error can quote the line that holds the key.
        raise Refused(f"the key file isn't in the expected form; run setup again: {path}") from None
    cfg.key_file = (st.st_dev, st.st_ino)
    return cfg


def save_config(cfg: Config) -> str:
    """Write the key file atomically. The old file stays until the new one is complete."""
    path = rc_path()
    folder, name = os.path.split(path)
    os.makedirs(os.path.dirname(folder) or "/", exist_ok=True)
    with opened_dir(folder, "the key file's folder", create=True) as dir_fd:
        content = cfg.serialize().encode()
        temp = write_new_file(dir_fd, ".zuliprc.", lambda fd: write_all(fd, content))
        try:
            os.replace(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        finally:
            remove_quietly(temp, dir_fd)
    return path
