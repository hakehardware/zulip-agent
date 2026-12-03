"""Shared test support: the zipapp built once from src/, and a test case wired to a stand-in Zulip."""

from __future__ import annotations

import atexit
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import stub_zulip as stub

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# The tests run the bundled file that ships: the one named by ZULIP_AGENT_BUNDLE (a release
# being checked), or else one built fresh from src/, once per run.
if os.environ.get("ZULIP_AGENT_BUNDLE"):
    SCRIPT = os.path.abspath(os.environ["ZULIP_AGENT_BUNDLE"])
else:
    _BUILD_DIR = tempfile.mkdtemp(prefix="za-build-")
    atexit.register(shutil.rmtree, _BUILD_DIR, ignore_errors=True)
    SCRIPT = os.path.join(_BUILD_DIR, "zulip-agent")
    subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "build_zipapp.py"), SCRIPT], check=True, capture_output=True
    )

_KEYS = (stub.KEY, stub.OTHER_KEY, stub.HUMAN_KEY)
ALL_KEYS = (
    *_KEYS,
    *(base64.b64encode(f"{e}:{k}".encode()).decode() for e in (stub.BOT, stub.OTHER_BOT, stub.HUMAN) for k in _KEYS),
)

__all__ = ["ROOT", "SCRIPT", "ZulipAgentTestCase", "stub"]


class ZulipAgentTestCase(unittest.TestCase):
    """Each test gets its own stand-in Zulip and its own empty home folder."""

    def setUp(self):
        self.server, self.state, self.site = stub.start()
        self.home = tempfile.mkdtemp(prefix="za-home-")
        self.outputs = []

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.home, ignore_errors=True)
        for out in self.outputs:  # no key ever shows, in any output of any test
            for key in ALL_KEYS:
                self.assertNotIn(key, out)

    def run_cmd(self, *args, stdin: str | bytes = "", env=None, code=0, cwd=None):
        e = {"HOME": self.home, "PATH": os.environ.get("PATH", ""), **(env or {})}
        data = stdin if isinstance(stdin, bytes) else stdin.encode()
        p = subprocess.run([sys.executable, SCRIPT, *args], input=data, capture_output=True, env=e, timeout=30, cwd=cwd)
        p.stdout, p.stderr = p.stdout.decode("utf-8"), p.stderr.decode("utf-8")  # strict: bad output fails
        self.outputs += [p.stdout, p.stderr]
        if code is not None:
            self.assertEqual(p.returncode, code, f"stdout={p.stdout!r} stderr={p.stderr!r}")
        return p

    @property
    def rc(self):
        return os.path.join(self.home, ".config/zulip-agent/zuliprc")

    @property
    def share(self):
        return os.path.join(self.home, "zulip-share")

    def setup_ok(self):
        return self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=stub.KEY + "\n")

    def write_rc(self, site=None, mode=0o600):
        os.makedirs(os.path.dirname(self.rc), mode=0o700, exist_ok=True)
        with open(self.rc, "w") as f:
            f.write(
                f"[api]\nemail={stub.BOT}\nkey={stub.KEY}\nsite={site or self.site}\n\n"
                "[zulip-agent]\nchannel=agents\nchannel_id=7\n"
            )
        os.chmod(self.rc, mode)

    def in_process(self, code, **env):
        """Run Python against the bundled package itself, for what a command can't reach."""
        return subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "PYTHONPATH": SCRIPT, **env},
        )
