"""The command line: arguments, dispatch, and how failures are reported."""

from __future__ import annotations

import argparse
import os
import sys

from zulip_agent import __version__, commands
from zulip_agent.config import DEFAULT_CHANNEL
from zulip_agent.errors import Refused, ZulipError, redact

DESCRIPTION = """\
A confined Zulip client for an AI agent talking in one channel.

Everything it does stays in the one channel and on the one site named in its key file
(~/.config/zulip-agent/zuliprc, or $ZULIP_AGENT_RC). It uploads only from ~/zulip-share/,
saves only into ~/zulip-share/inbox/, follows no links or redirects, never prints the key,
and keeps no log or cache."""


def _positive(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zulip-agent", description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", action="version", version=f"zulip-agent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("setup", help="save the bot's key, after checking it with Zulip")
    p.add_argument("email", metavar="EMAIL", help="the bot's email, as Zulip shows it")
    p.add_argument(
        "--site", metavar="URL", required=True, help="the Zulip server, for example https://chat.example.com"
    )
    p.add_argument(
        "--channel",
        metavar="NAME",
        default=DEFAULT_CHANNEL,
        help=f"the one channel to use (default: {DEFAULT_CHANNEL})",
    )
    p.set_defaults(run=commands.setup)

    sub.add_parser("whoami", help="show which bot this is").set_defaults(run=commands.whoami)

    p = sub.add_parser("topics", help="list the channel's topics, newest first")
    p.add_argument("--limit", metavar="N", type=_positive, default=20, help="how many topics to list (default: 20)")
    p.set_defaults(run=commands.topics)

    p = sub.add_parser("read", help="print a topic's messages, oldest first")
    p.add_argument("topic", metavar="TOPIC", help="the topic's name")
    p.add_argument("--limit", metavar="N", type=_positive, default=50, help="how many messages to print (default: 50)")
    p.add_argument("--before", type=int, metavar="MESSAGE_ID", help="read the messages before this message")
    p.set_defaults(run=commands.read)

    p = sub.add_parser("mentions", help="list topics where you were mentioned, marking those needing a reply")
    p.add_argument(
        "--limit", metavar="N", type=_positive, default=100, help="how many recent mentions to look at (default: 100)"
    )
    p.set_defaults(run=commands.mentions)

    p = sub.add_parser("send", help="post standard input (or --message) to a topic")
    p.add_argument("topic", metavar="TOPIC", help="the topic's name, 1 to 60 characters")
    p.add_argument("--message", metavar="TEXT", help="the text to post, instead of standard input")
    p.set_defaults(run=commands.send)

    p = sub.add_parser("upload", help="upload a file from ~/zulip-share/ and print its link")
    p.add_argument(
        "path", metavar="PATH", help="a file inside ~/zulip-share/ (a relative path starts from the current folder)"
    )
    p.set_defaults(run=commands.upload)

    p = sub.add_parser("fetch", help="download a message's file into ~/zulip-share/inbox/")
    p.add_argument("message_id", metavar="MESSAGE_ID", type=int, help="the message that links the file")
    p.add_argument("--pick", metavar="N", type=_positive, help="which file, when the message links several")
    p.set_defaults(run=commands.fetch)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one command. A failure once it has started ends in one line on stderr, never a traceback or the key.

    Argument errors are argparse's own usage message. When the reader of the output has gone (`| head`),
    it ends silently.
    """
    args = build_parser().parse_args(argv)
    try:
        code = int(args.run(args))
        sys.stdout.flush()  # inside the try, so a closed pipe is handled here and not at exit
        return code
    except Refused as e:
        print(f"zulip-agent: refused: {redact(str(e))}", file=sys.stderr)
    except ZulipError as e:
        print(f"zulip-agent: {redact(str(e))}", file=sys.stderr)
    except BrokenPipeError:
        # Whatever was reading the output stopped (`| head`). Say nothing more on a pipe that's gone.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (KeyError, TypeError, ValueError, OverflowError):
        # Fixed messages from here on: what broke may hold anything the server chose to send.
        print("zulip-agent: Zulip's answer wasn't in the expected form; nothing more was done", file=sys.stderr)
    except KeyboardInterrupt:
        print("zulip-agent: interrupted; nothing more was done", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"zulip-agent: stopped by an unexpected {type(e).__name__}; nothing more was done", file=sys.stderr)
    return 1


def run() -> None:
    """Entry point for the zipapp, whose generated launcher ignores a return value."""
    sys.exit(main())
