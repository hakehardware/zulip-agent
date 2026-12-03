"""Sending: what is posted, where, and what is refused."""

from __future__ import annotations

from support import ZulipAgentTestCase, stub


class SendingTest(ZulipAgentTestCase):
    def test_send_posts_stdin_to_the_channel(self):
        self.setup_ok()
        p = self.run_cmd("send", "unit 2 test", stdin="hello\nsecond line\n")
        self.assertIn("Sent message", p.stdout)
        msg = self.state.messages[-1]
        self.assertEqual(
            (msg["display_recipient"], msg["subject"], msg["content"]), ("agents", "unit 2 test", "hello\nsecond line")
        )
        post = [r for r in self.state.requests if r["method"] == "POST"][-1]
        self.assertEqual(post["params"]["type"], "channel")

    def test_send_refuses_bad_topics_and_empty_or_long_text(self):
        self.setup_ok()
        self.run_cmd("send", "x" * 61, stdin="hi", code=1)
        self.run_cmd("send", "two\nlines", stdin="hi", code=1)
        self.run_cmd("send", "t", stdin="  \n", code=1)
        self.run_cmd("send", "t", stdin="y" * 10001, code=1)
        self.assertEqual(self.state.messages, [])

    def test_long_input_hidden_behind_newlines_is_refused(self):
        self.setup_ok()
        self.run_cmd("send", "t", stdin="y" * 9990 + "\n" * 20 + "tail", code=1)
        self.assertEqual(self.state.messages, [])
        self.run_cmd("send", "t", stdin="y" * 10000 + "\n")
        self.assertEqual(len(self.state.messages[-1]["content"]), 10000)

    def test_a_channel_named_like_a_number_is_sent_by_its_id(self):
        self.run_cmd("setup", stub.BOT, "--site", self.site, "--channel", "8", stdin=stub.KEY + "\n")
        self.run_cmd("send", "t", stdin="hello")
        self.assertEqual(self.state.messages[-1]["display_recipient"], "8")  # not "random", whose ID is 8

    def test_zulip_errors_are_reported_without_retrying(self):
        self.setup_ok()
        self.state.users[stub.BOT]["key"] = "TestkeyTestkeyTestkeyTestkey0009"
        p = self.run_cmd("send", "t", stdin="hi", code=1)
        self.assertIn("INVALID_API_KEY", p.stderr)
        self.assertEqual(len([r for r in self.state.requests if r["method"] == "POST"]), 1)

    def test_text_that_isnt_utf8_is_refused_as_such(self):
        self.setup_ok()
        p = self.run_cmd("send", "t", stdin=b"caf\xe9\n", code=1)
        self.assertIn("isn't UTF-8", p.stderr)
        self.assertEqual(self.state.messages, [])
