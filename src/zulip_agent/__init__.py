"""zulip-agent: a small, careful client for an agent talking in one Zulip channel."""

import sys

# The zipapp can be started by any python3, so say so plainly rather than fail later on a missing name.
if sys.version_info < (3, 11):  # noqa: UP036
    raise SystemExit("zulip-agent needs Python 3.11 or newer")

__version__ = "0.1.0"
