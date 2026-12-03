"""What a server answers is never trusted: redirects, errors, odd fields, repeated keys, TLS."""

from __future__ import annotations

import os
import socket
import subprocess
import sys

from support import SCRIPT, ZulipAgentTestCase, stub


class ServerAnswersTest(ZulipAgentTestCase):
    def test_redirects_are_refused(self):
        self.setup_ok()
        self.state.redirect_me = True
        p = self.run_cmd("whoami", code=1)
        self.assertIn("redirect", p.stderr)

    def test_a_server_that_repeats_the_key_is_redacted(self):
        self.setup_ok()
        self.state.echo_auth_in_errors = True
        self.state.users[stub.BOT]["key"] = "TestkeyTestkeyTestkeyTestkey0009"
        p = self.run_cmd("whoami", code=1)
        self.assertIn("[key removed]", p.stderr)

    def test_server_text_that_repeats_the_key_is_redacted(self):
        self.setup_ok()
        self.state.name_holds_key = True
        p = self.run_cmd("whoami")
        self.assertIn("[key removed]", p.stdout)  # tearDown checks no key shows

    def test_an_answer_in_the_wrong_form_gives_a_fixed_message(self):
        self.setup_ok()
        self.state.bad_user_id = True
        p = self.run_cmd("whoami", code=1)
        self.assertIn("wasn't in the expected form", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_an_http_error_claiming_success_is_an_error(self):
        self.setup_ok()
        self.state.error_says_success = True
        p = self.run_cmd("whoami", code=1)
        self.assertIn("500", p.stderr)
        self.assertEqual(p.stdout, "")

    def test_retry_after_is_shown_only_as_a_number(self):
        self.setup_ok()
        self.state.forged_retry_after = True
        p = self.run_cmd("whoami", code=1)
        self.assertNotIn("forged", p.stderr)
        self.assertEqual(len(p.stderr.strip().splitlines()), 1, p.stderr)

    def test_tls_session_keys_are_never_logged(self):
        log = os.path.join(self.home, "keys.log")
        code = "from zulip_agent.client import tls_context; print(tls_context().keylog_filename)"
        p = self.in_process(code, SSLKEYLOGFILE=log)
        self.assertEqual(p.stdout.strip(), "None", p.stderr)
        self.assertFalse(os.path.exists(log), "the key log file was created")
        p = self.in_process(code, SSLKEYLOGFILE=os.path.join(self.home, "no", "such", "keys.log"))
        self.assertEqual(p.stdout.strip(), "None", p.stderr)

    def test_json_nested_too_deep_is_an_error_not_a_traceback(self):
        self.setup_ok()
        self.state.deep_json = True
        p = self.run_cmd("whoami", code=1)  # some Pythons parse it and some run out of stack: neither crashes
        self.assertEqual(len(p.stderr.splitlines()), 1, p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_proxy_settings_are_ignored(self):
        self.setup_ok()
        dead = "http://127.0.0.1:9"
        names = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
        p = self.run_cmd("whoami", env=dict.fromkeys(names, dead))
        self.assertIn("builder", p.stdout)

    def test_a_server_that_never_answers_is_given_up_on(self):
        # The same timeout the tool uses, shortened from 30 seconds to 1 for the test.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)  # accepts the connection, then never says anything
            site = f"http://127.0.0.1:{listener.getsockname()[1]}"
            code = (
                "from zulip_agent import client\n"
                "from zulip_agent.config import Config\n"
                "from zulip_agent.errors import Refused\n"
                "client.TIMEOUT = 1\n"
                f"cfg = Config({stub.BOT!r}, {stub.KEY!r}, {site!r}, 'agents', 7)\n"
                "try:\n"
                "    client.api(cfg, 'GET', '/api/v1/users/me')\n"
                "    print('answered')\n"
                "except Refused as e:\n"
                "    print('refused', e)\n"
            )
            p = self.in_process(code)
        self.assertTrue(p.stdout.startswith("refused could not reach"), p.stdout + p.stderr)

    def test_a_reader_that_stops_early_gets_no_traceback(self):
        self.setup_ok()
        for i in range(300):
            self.state.add(stub.OTHER_BOT, "agents", "t", f"{i} " + "x" * 1000)
        env = {"HOME": self.home, "PATH": os.environ.get("PATH", "")}
        with subprocess.Popen(
            [sys.executable, SCRIPT, "read", "t", "--limit", "300"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        ) as p:
            p.stdout.readline()
            p.stdout.close()  # like `| head -1`
            p.wait(timeout=30)  # before reading stderr, so a hang fails the test rather than blocking it
            err = p.stderr.read().decode()
        self.outputs.append(err)
        self.assertEqual(err, "")
        self.assertEqual(p.returncode, 1)
