"""Setup and the key file: what is saved, where, and what is refused."""

from __future__ import annotations

import os
import stat

from support import ZulipAgentTestCase, stub


class SetupTest(ZulipAgentTestCase):
    def test_setup_saves_a_private_key_file(self):
        p = self.setup_ok()
        self.assertIn("user id 10", p.stdout)
        st = os.stat(self.rc)
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.rc)).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.share).st_mode), 0o700)
        with open(self.rc) as f:
            self.assertIn(stub.KEY, f.read())

    def test_setup_refuses_another_bots_key_and_keeps_the_old_file(self):
        self.setup_ok()
        with open(self.rc) as f:
            before = f.read()
        p = self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=stub.OTHER_KEY + "\n", code=1)
        self.assertIn("nothing was saved", p.stderr)
        with open(self.rc) as f:
            self.assertEqual(f.read(), before)
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.rc)) if n != "zuliprc"], [])

    def test_setup_refuses_a_channel_the_bot_cannot_see(self):
        p = self.run_cmd("setup", stub.BOT, "--site", self.site, "--channel", "nowhere", stdin=stub.KEY + "\n", code=1)
        self.assertIn("subscribe it first", p.stderr)
        self.assertFalse(os.path.exists(self.rc))

    def test_the_channel_comes_from_the_key_file(self):
        self.run_cmd("setup", stub.BOT, "--site", self.site, "--channel", "random", stdin=stub.KEY + "\n")
        self.state.add(stub.OTHER_BOT, "agents", "t", "in agents")
        self.state.add(stub.OTHER_BOT, "random", "t", "in random")
        p = self.run_cmd("read", "t")
        self.assertIn("in random", p.stdout)
        self.assertNotIn("in agents", p.stdout)

    def test_setup_refuses_a_person(self):
        self.run_cmd("setup", stub.HUMAN, "--site", self.site, stdin=stub.HUMAN_KEY + "\n", code=1)
        self.assertFalse(os.path.exists(self.rc))

    def test_setup_refuses_a_bad_shape_and_plain_http_elsewhere(self):
        self.run_cmd("setup", stub.BOT, "--site", self.site, stdin="not a key!\n", code=1)
        p = self.run_cmd("setup", stub.BOT, "--site", "http://chat.test", stdin=stub.KEY + "\n", code=1)
        self.assertIn("https", p.stderr)
        self.assertFalse(os.path.exists(self.rc))

    def test_every_command_refuses_a_key_file_others_can_read(self):
        self.write_rc(mode=0o644)
        p = self.run_cmd("whoami", code=1)
        self.assertIn("must be 600", p.stderr)
        os.chmod(self.rc, 0o700)  # executable is not 600 either
        self.run_cmd("whoami", code=1)

    def test_a_linked_key_file_is_refused(self):
        self.write_rc()
        real = self.rc + ".real"
        os.rename(self.rc, real)
        os.symlink(real, self.rc)
        p = self.run_cmd("whoami", code=1)
        self.assertIn("link", p.stderr)

    def test_a_key_file_pointing_at_plain_http_elsewhere_is_refused(self):
        self.write_rc(site="http://chat.test")
        self.run_cmd("whoami", code=1)

    def test_a_malformed_key_file_never_shows_its_lines(self):
        os.makedirs(os.path.dirname(self.rc), mode=0o700)
        with open(self.rc, "w") as f:
            f.write(f"key={stub.KEY}\n[api\n")
        os.chmod(self.rc, 0o600)
        p = self.run_cmd("whoami", code=1)
        self.assertIn("expected form", p.stderr)

    def test_setup_refuses_a_linked_share_and_saves_no_key(self):
        elsewhere = os.path.join(self.home, "elsewhere")
        os.mkdir(elsewhere, 0o700)
        os.symlink(elsewhere, self.share)
        p = self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=stub.KEY + "\n", code=1)
        self.assertIn("link", p.stderr)
        self.assertFalse(os.path.exists(self.rc))

    def test_an_oversized_key_file_is_refused(self):
        self.write_rc()
        with open(self.rc, "a") as f:
            f.write("# " + "x" * 70000 + "\n")
        p = self.run_cmd("whoami", code=1)
        self.assertIn("larger than", p.stderr)

    def test_the_key_file_variable_is_used_when_there_is_no_default_file(self):
        other = os.path.join(self.home, "elsewhere", "bot.zuliprc")
        p = self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=stub.KEY + "\n", env={"ZULIP_AGENT_RC": other})
        self.assertIn(other, p.stdout)
        self.assertTrue(os.path.exists(other))
        self.assertFalse(os.path.exists(self.rc))
        self.run_cmd("whoami", code=1)  # without the variable there is no key file
        p = self.run_cmd("whoami", env={"ZULIP_AGENT_RC": other})
        self.assertIn("builder", p.stdout)

    def test_setup_saves_nothing_when_zulip_answers_in_the_wrong_form(self):
        self.state.bad_user_id = True
        p = self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=stub.KEY + "\n", code=1)
        self.assertIn("wasn't in the expected form", p.stderr)
        self.assertFalse(os.path.exists(self.rc))
        self.assertFalse(os.path.exists(self.share))

    def test_setup_refuses_a_key_zulip_says_is_another_accounts(self):
        self.state.wrong_email = True
        p = self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=stub.KEY + "\n", code=1)
        self.assertIn("different account", p.stderr)
        self.assertFalse(os.path.exists(self.rc))

    def test_every_command_refuses_a_key_folder_others_can_enter(self):
        self.write_rc()
        os.chmod(os.path.dirname(self.rc), 0o755)  # noqa: S103 -- the case under test
        p = self.run_cmd("whoami", code=1)
        self.assertIn("must be 700", p.stderr)

    def test_a_key_that_isnt_text_is_refused_as_such(self):
        p = self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=b"\xff\xfe\n", code=1)
        self.assertIn("nothing was saved", p.stderr)
        self.assertNotIn("Zulip's answer", p.stderr)
        self.assertFalse(os.path.exists(self.rc))

    def test_a_bad_number_is_explained(self):
        self.write_rc()
        p = self.run_cmd("topics", "--limit", "abc", code=2)
        self.assertIn("--limit: must be a whole number", p.stderr)
