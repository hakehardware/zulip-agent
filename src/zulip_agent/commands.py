"""What each command does. Each returns an exit code and raises Refused or ZulipError to stop."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import shlex
import stat
import sys
import urllib.parse
import uuid
import warnings
from typing import Any

from zulip_agent import client, safefs
from zulip_agent.config import Config, check_channel, check_email, check_key, check_site, load_config, save_config
from zulip_agent.errors import Refused, ZulipError, redact
from zulip_agent.text import BANNER, HEADER_CONTROL, clean, first_line, message_lines, quoted, when

SHARE = "~/zulip-share"
INBOX = "inbox"
MAX_MESSAGE = 10000  # characters, Zulip's default
MAX_TOPIC = 60  # characters, Zulip's default


def share_path() -> str:
    return os.path.expanduser(SHARE)


# ---------------------------------------------------------------- setup and identity


def _read_utf8(limit: int, what: str, *, line: bool = False) -> str | None:
    """Up to `limit` bytes of standard input (or its first line) as strict UTF-8, whatever the locale.

    None if there was more than that.
    """
    raw = sys.stdin.buffer.readline(limit + 1) if line else sys.stdin.buffer.read(limit + 1)
    if len(raw) > limit:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"standard input isn't UTF-8 text; {what}") from None


def _read_key() -> str:
    if not sys.stdin.isatty():
        return (_read_utf8(1024, "nothing was saved", line=True) or "").strip()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("Paste the bot's API key, then Enter (nothing will show): ").strip()
        except getpass.GetPassWarning:
            raise Refused("this terminal can't hide what's typed; nothing was read") from None


def setup(args: argparse.Namespace) -> int:
    email, site, channel = check_email(args.email), check_site(args.site), check_channel(args.channel)
    cfg = Config(email, check_key(_read_key()), site, channel)
    try:
        me = client.api(cfg, "GET", "/api/v1/users/me")
    except ZulipError as e:
        raise Refused(f"Zulip refused that email and key ({e.code}); nothing was saved") from None
    if me.get("is_bot") is not True:
        raise Refused("that account is not a bot; nothing was saved")
    if str(me.get("email", "")).lower() != email.lower():
        raise Refused("Zulip answered for a different account; nothing was saved")
    user_id, name = int(me["user_id"]), clean(me.get("full_name", "?"))
    try:
        cfg.channel_id = int(client.api(cfg, "GET", "/api/v1/get_stream_id", {"stream": channel})["stream_id"])
    except ZulipError:
        raise Refused(f"the bot can't see a channel named {channel!r}; subscribe it first. Nothing was saved") from None

    # The share folders first, so a failure here leaves any old key file as it was.
    with safefs.opened_dir(share_path(), "the share folder", create=True) as share_fd:
        os.close(safefs.open_dir(INBOX, "the inbox folder", dir_fd=share_fd, create=True))
    path = save_config(cfg)
    print(
        f"Saved the key for {name} ({email}, user id {user_id}) "
        f"in {path}, for #{channel}. Share files through {share_path()}."
    )
    return 0


def whoami(args: argparse.Namespace) -> int:
    cfg = load_config()
    me = client.api(cfg, "GET", "/api/v1/users/me")
    print(
        redact(
            f"{clean(me.get('full_name', '?'))} <{clean(me.get('email', '?'))}>, user id {int(me['user_id'])}, "
            f"bot: {me.get('is_bot') is True}, site: {cfg.site}, channel: #{cfg.channel}"
        )
    )
    return 0


# ---------------------------------------------------------------- reading


def topics(args: argparse.Namespace) -> int:
    cfg = load_config()
    found = client.api(cfg, "GET", f"/api/v1/users/me/{cfg.channel_id}/topics")["topics"]
    if not found:
        print(f"#{cfg.channel} has no topics yet.")
    for topic in found[: args.limit]:
        print(redact(f"{int(topic['max_id'])}  {quoted(topic['name'])}"))
    return 0


def read(args: argparse.Namespace) -> int:
    cfg = load_config()
    topic = args.topic.strip()
    anchor = args.before if args.before is not None else "newest"
    answer = client.get_messages(
        cfg, [{"operator": "topic", "operand": topic}], args.limit, anchor=anchor, include_anchor=args.before is None
    )
    messages = [m for m in client.messages_of(answer) if client.in_channel(cfg, m)]
    print(BANNER.format(channel=cfg.channel))
    if not messages:
        print(f"No messages in #{cfg.channel} > {clean(topic)}.")
        return 0
    if not answer.get("found_oldest", True):
        oldest = int(messages[0]["id"])
        print(f"(older messages exist: zulip-agent read --before {oldest} -- {clean(shlex.quote(topic))})")
    for message in messages:
        for line in message_lines(message):
            print(line)
    return 0


def mentions(args: argparse.Namespace) -> int:
    cfg = load_config()
    me = client.api(cfg, "GET", "/api/v1/users/me")
    my_id, my_email = int(me["user_id"]), str(me["email"])
    answer = client.get_messages(cfg, [{"operator": "is", "operand": "mentioned"}], args.limit)
    latest: dict[str, dict[str, Any]] = {}
    for message in client.messages_of(answer):
        if not client.in_channel(cfg, message) or int(message.get("sender_id", -1)) == my_id:
            continue
        # Zulip treats topic names without regard to case, so "Deploy" and "deploy" are one topic.
        topic = str(message.get("subject", "")).lower()
        if topic not in latest or int(message["id"]) > int(latest[topic]["id"]):
            latest[topic] = message
    print(BANNER.format(channel=cfg.channel))
    if not latest:
        print(f"No mentions of you in #{cfg.channel}.")
        return 0
    waiting = 0
    for message in sorted(latest.values(), key=lambda m: int(m["id"]), reverse=True):
        topic = message.get("subject", "")
        mine = client.messages_of(
            client.get_messages(
                cfg, [{"operator": "topic", "operand": topic}, {"operator": "sender", "operand": my_email}], 1
            )
        )
        my_last = max((int(m["id"]) for m in mine if client.in_channel(cfg, m)), default=0)
        needs_reply = int(message["id"]) > my_last
        waiting += needs_reply
        # The fields the server sets first, then each one a person chose, quoted.
        print(
            redact(  # the whole line, numbers included: a key may be all digits
                f"{'NEEDS REPLY' if needs_reply else 'answered   '}  message {int(message['id'])} | "
                f"{when(message['timestamp'])} | user {int(message['sender_id'])} | "
                f"name {quoted(message.get('sender_full_name', '?'))} | topic {quoted(topic)} | "
                f"starts {quoted(first_line(message))}"
            )
        )
    print(f"{waiting} topic(s) need a reply. Read each in full first: zulip-agent read -- TOPIC")
    return 0


# ---------------------------------------------------------------- posting


def _message_text(args: argparse.Namespace) -> str:
    too_long = f"the message is longer than {MAX_MESSAGE} characters; split it or upload a file"
    if args.message is not None:
        content = str(args.message)
    elif sys.stdin.isatty():
        raise Refused("give the text on standard input (for example a heredoc) or with --message")
    else:
        # At most 4 bytes a character, and one trailing newline may go past the limit.
        read = _read_utf8(4 * (MAX_MESSAGE + 1), "nothing was sent")
        if read is None or len(read) > MAX_MESSAGE + 1:
            raise Refused(too_long)
        content = read
    content = content.strip("\n")
    if not content.strip():
        raise Refused("the message is empty")
    if len(content) > MAX_MESSAGE:
        raise Refused(too_long)
    return content


def send(args: argparse.Namespace) -> int:
    cfg = load_config()
    topic = args.topic.strip()
    if not topic or len(topic) > MAX_TOPIC or HEADER_CONTROL.search(topic):
        raise Refused(f"the topic must be 1 to {MAX_TOPIC} characters on one line")
    content = _message_text(args)
    # `to` is the channel's ID: a name made of digits would be read as some other channel's ID.
    params = {"type": "channel", "to": str(cfg.channel_id), "topic": topic, "content": content}
    answer = client.api(cfg, "POST", "/api/v1/messages", params)
    link = answer.get("message_link") or answer.get("message_url") or ""
    print(f"Sent message {int(answer['id'])} to #{cfg.channel} > {clean(topic)}. {clean(link)}".rstrip())
    return 0


# ---------------------------------------------------------------- files


def _read_from_share(path: str, key_file: tuple[int, int] | None) -> tuple[str, bytes]:
    steps = safefs.steps_below(share_path(), path)
    with safefs.opened_dir(share_path(), "the share folder") as share_fd:
        fd = safefs.open_file_below(share_fd, steps)
    too_big = f"the file is larger than {client.MAX_FILE // (1024 * 1024)} MB"
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise Refused("only ordinary files can be uploaded")
        if (st.st_dev, st.st_ino) == key_file:
            raise Refused("that file is the key file (or a hard link to it); it is never uploaded")
        if st.st_size > client.MAX_FILE:
            raise Refused(too_big)
        data = f.read(client.MAX_FILE + 1)
    if len(data) > client.MAX_FILE:
        raise Refused(too_big)
    return steps[-1], data


def upload(args: argparse.Namespace) -> int:
    cfg = load_config()
    filename, data = _read_from_share(args.path, cfg.key_file)
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", filename) or "file"
    boundary = uuid.uuid4().hex
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="filename"; filename="{name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    )
    body = head.encode() + data + f"\r\n--{boundary}--\r\n".encode()
    answer = client.api(
        cfg, "POST", "/api/v1/user_uploads", body=body, content_type=f"multipart/form-data; boundary={boundary}"
    )
    url = answer.get("url") or answer.get("uri")
    if not isinstance(url, str) or client.upload_parts(cfg, url) is None:
        raise ZulipError(200, "UNEXPECTED", "the upload answer had no /user_uploads/ link")
    shown = clean(answer.get("filename") or name).replace("]", ")").replace("[", "(")
    print(f"Uploaded {len(data)} bytes. Put this link in your message: [{shown}]({clean(url)})")
    return 0


def _saved_name(quoted_path: str) -> tuple[str, str]:
    base = redact(urllib.parse.unquote(quoted_path.rsplit("/", 1)[-1]))
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")[:120] or "file"
    stem, dot, ext = base.rpartition(".")
    return (stem, "." + ext) if dot and stem else (base, "")


def fetch(args: argparse.Namespace) -> int:
    cfg = load_config()
    message_id = int(args.message_id)
    # Ask through the channel's narrow, so nothing outside the channel is even read.
    answer = client.get_messages(cfg, [{"operator": "id", "operand": message_id}], 0, anchor=message_id)
    message = next(
        (m for m in client.messages_of(answer) if int(m.get("id", -1)) == message_id and client.in_channel(cfg, m)),
        None,
    )
    if message is None:
        raise Refused(f"message {message_id} isn't in #{cfg.channel}; not fetched")
    found = client.upload_links(cfg, str(message.get("content", "")))
    if not found:
        raise Refused(f"message {message_id} links no file uploaded to this site")
    if args.pick is None and len(found) > 1:
        for number, (_, quoted) in enumerate(found, 1):
            print(f"{number}: {clean(urllib.parse.unquote(quoted))}")
        raise Refused("the message links several files; choose one with --pick N")
    index = (args.pick if args.pick is not None else 1) - 1
    if not 0 <= index < len(found):
        raise Refused("--pick is out of range")
    realm, quoted = found[index]
    url = client.temporary_download_url(cfg, realm, quoted)

    with safefs.opened_dir(share_path(), "the share folder") as share_fd:
        inbox_fd = safefs.open_dir(INBOX, "the inbox folder", dir_fd=share_fd, create=True)
    try:
        size = 0

        def fill(fd: int) -> None:
            nonlocal size
            size = client.download(url, fd)

        temp = safefs.write_new_file(inbox_fd, ".fetch.", fill)
        try:
            name = safefs.link_without_overwriting(inbox_fd, temp, *_saved_name(quoted))
        finally:
            safefs.remove_quietly(temp, inbox_fd)
    finally:
        os.close(inbox_fd)
    print(f"Saved {size} bytes from message {message_id} to {clean(os.path.join(share_path(), INBOX, name))}")
    return 0
