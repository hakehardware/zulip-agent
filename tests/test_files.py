"""Files: uploads only from the share folder, downloads only into its inbox."""

from __future__ import annotations

import json
import os
import time

from support import ZulipAgentTestCase, stub


class FilesTest(ZulipAgentTestCase):
    def test_upload_only_from_the_share_folder(self):
        self.setup_ok()
        outside = os.path.join(self.home, "secret.txt")
        with open(outside, "w") as f:
            f.write("SECRET")
        p = self.run_cmd("upload", outside, code=1)
        self.assertIn("only files inside", p.stderr)
        link = os.path.join(self.share, "looks-fine.txt")
        os.symlink(outside, link)
        self.run_cmd("upload", link, code=1)
        sneaky = os.path.join(self.share, "..", "secret.txt")
        self.run_cmd("upload", sneaky, code=1)
        self.assertEqual(self.state.uploads, {})

    def test_uploads_through_a_linked_folder_are_refused(self):
        self.setup_ok()
        outside = os.path.join(self.home, "outside")
        os.mkdir(outside)
        with open(os.path.join(outside, "secret.txt"), "w") as f:
            f.write("SECRET")
        os.symlink(outside, os.path.join(self.share, "sub"))
        self.run_cmd("upload", os.path.join(self.share, "sub", "secret.txt"), code=1)
        self.assertEqual(self.state.uploads, {})

    def test_a_fifo_in_the_share_is_refused_without_hanging(self):
        self.setup_ok()
        fifo = os.path.join(self.share, "pipe")
        os.mkfifo(fifo)
        p = self.run_cmd("upload", fifo, code=1)
        self.assertIn("ordinary files", p.stderr)

    def test_upload_and_fetch_round_trip_never_overwrites(self):
        self.setup_ok()
        src = os.path.join(self.share, "report.txt")
        with open(src, "w") as f:
            f.write("passed 12, failed 0")
        p = self.run_cmd("upload", src)
        link = p.stdout.split("message: ", 1)[1].strip()
        self.assertTrue(link.startswith("[report.txt](/user_uploads/2/"))
        mid = self.state.add(stub.OTHER_BOT, "agents", "t", f"here it is {link}")
        self.run_cmd("fetch", str(mid))
        self.run_cmd("fetch", str(mid))
        inbox = os.path.join(self.share, "inbox")
        self.assertEqual(sorted(os.listdir(inbox)), ["report-1.txt", "report.txt"])
        with open(os.path.join(inbox, "report.txt")) as f:
            self.assertEqual(f.read(), "passed 12, failed 0")
        downloads = [r for r in self.state.requests if r["path"].startswith("/user_uploads/temporary/")]
        self.assertEqual([r["auth"] for r in downloads], ["", ""])  # the key never goes with a download

    def test_fetch_with_several_files_asks_which(self):
        self.setup_ok()
        links = []
        for name in ("one.txt", "two.txt"):
            with open(os.path.join(self.share, name), "w") as f:
                f.write(name)
            links.append(self.run_cmd("upload", os.path.join(self.share, name)).stdout.split("message: ", 1)[1].strip())
        mid = self.state.add(stub.OTHER_BOT, "agents", "t", " and ".join(links))
        p = self.run_cmd("fetch", str(mid), code=1)
        self.assertIn("--pick", p.stderr)
        self.run_cmd("fetch", str(mid), "--pick", "0", code=2)
        p = self.run_cmd("fetch", str(mid), "--pick", "3", code=1)
        self.assertIn("out of range", p.stderr)
        self.assertEqual(os.listdir(os.path.join(self.share, "inbox")), [])
        self.run_cmd("fetch", str(mid), "--pick", "2")
        self.assertEqual(os.listdir(os.path.join(self.share, "inbox")), ["two.txt"])

    def test_fetch_asks_through_the_channel_narrow(self):
        self.setup_ok()
        src = os.path.join(self.share, "a.txt")
        with open(src, "w") as f:
            f.write("x")
        link = self.run_cmd("upload", src).stdout.split("message: ", 1)[1].strip()
        mid = self.state.add(stub.OTHER_BOT, "agents", "t", link)
        self.run_cmd("fetch", str(mid))
        paths = [r["path"] for r in self.state.requests]
        self.assertNotIn(f"/api/v1/messages/{mid}", paths)
        get = [r for r in self.state.requests if r["path"] == "/api/v1/messages"][-1]
        self.assertIn({"operator": "id", "operand": mid}, json.loads(get["params"]["narrow"]))

    def test_fetch_refuses_other_channels_foreign_hosts_and_oversize(self):
        self.setup_ok()
        src = os.path.join(self.share, "a.txt")
        with open(src, "w") as f:
            f.write("x")
        link = self.run_cmd("upload", src).stdout.split("message: ", 1)[1].strip()
        elsewhere = self.state.add(stub.OTHER_BOT, "random", "t", link)
        p = self.run_cmd("fetch", str(elsewhere), code=1)
        self.assertIn("isn't in #agents", p.stderr)
        here = self.state.add(stub.OTHER_BOT, "agents", "t", link)
        self.state.foreign_temp_url = True
        p = self.run_cmd("fetch", str(here), code=1)
        self.assertIn("another host", p.stderr)
        self.state.foreign_temp_url = False
        token = next(iter(self.state.uploads))
        self.state.uploads[token] = b"0" * (25 * 1024 * 1024 + 1)
        p = self.run_cmd("fetch", str(here), code=1)
        self.assertIn("larger than", p.stderr)
        inbox = os.path.join(self.share, "inbox")
        self.assertEqual(os.listdir(inbox), [])  # no partial or temporary file left

    def test_fetch_refuses_links_to_other_hosts_and_traversal(self):
        self.setup_ok()
        src = os.path.join(self.share, "a.txt")
        with open(src, "w") as f:
            f.write("x")
        link = self.run_cmd("upload", src).stdout.split("](", 1)[1].rstrip(")\n")
        for content in (
            f"see https://elsewhere.test{link}",
            f"[x](/user_uploads/2/ab/%2e%2e/{link.rsplit('/', 1)[1]})",
            f"x{link}",
        ):
            mid = self.state.add(stub.OTHER_BOT, "agents", "t", content)
            p = self.run_cmd("fetch", str(mid), code=1)
            self.assertIn("links no file", p.stderr)

    def test_a_download_shorter_than_declared_is_not_saved(self):
        self.setup_ok()
        src = os.path.join(self.share, "a.txt")
        with open(src, "w") as f:
            f.write("partial")
        link = self.run_cmd("upload", src).stdout.split("message: ", 1)[1].strip()
        mid = self.state.add(stub.OTHER_BOT, "agents", "t", link)
        self.state.short_download = True
        p = self.run_cmd("fetch", str(mid), code=1)
        self.assertIn("stopped early", p.stderr)
        self.assertEqual(os.listdir(os.path.join(self.share, "inbox")), [])

    def test_the_download_deadline_stops_a_slow_trickle(self):
        self.state.drip = True
        self.state.uploads["slow"] = b"x" * 1000
        url = f"{self.site}/user_uploads/temporary/slow"
        code = (
            "import os, tempfile, time\n"
            "from zulip_agent import client\n"
            "from zulip_agent.errors import Refused\n"
            "client.DOWNLOAD_DEADLINE = 1\n"
            "fd, _ = tempfile.mkstemp()\n"
            "start = time.monotonic()\n"
            "try:\n"
            f"    client.download({url!r}, fd)\n"
            "    print('finished')\n"
            "except Refused as e:\n"
            "    print('refused', round(time.monotonic() - start), e)\n"
        )
        started = time.monotonic()
        p = self.in_process(code)
        self.assertTrue(p.stdout.startswith("refused 1 "), p.stdout + p.stderr)
        self.assertLess(time.monotonic() - started, 10)

    def test_write_all_survives_short_writes(self):
        code = (
            "import os, tempfile\n"
            "from zulip_agent import safefs\n"
            "real = os.write\n"
            "os.write = lambda fd, data: real(fd, bytes(data[:3]))\n"
            "fd, path = tempfile.mkstemp()\n"
            "safefs.write_all(fd, b'0123456789' * 10)\n"
            "os.close(fd)\n"
            "print(open(path, 'rb').read() == b'0123456789' * 10)\n"
        )
        p = self.in_process(code)
        self.assertEqual(p.stdout.strip(), "True", p.stderr)

    def test_the_key_file_is_never_uploaded_even_through_a_hard_link(self):
        self.setup_ok()
        os.link(self.rc, os.path.join(self.share, "notes.txt"))
        p = self.run_cmd("upload", os.path.join(self.share, "notes.txt"), code=1)
        self.assertIn("key file", p.stderr)
        self.assertFalse(self.state.uploads)

    def test_a_key_file_kept_inside_the_share_is_never_uploaded(self):
        inside = os.path.join(self.share, "bot.zuliprc")
        env = {"ZULIP_AGENT_RC": inside}
        self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=stub.KEY + "\n", env=env)
        p = self.run_cmd("upload", inside, env=env, code=1)
        self.assertIn("key file", p.stderr)
        self.assertFalse(self.state.uploads)

    def test_a_file_name_holding_the_key_is_redacted_when_saved_and_shown(self):
        self.setup_ok()
        self.state.uploads[f"ab_cd_{stub.KEY}_txt"] = b"data"
        mid = self.state.add(stub.OTHER_BOT, "agents", "t", f"see /user_uploads/2/ab/cd/{stub.KEY}.txt")
        self.run_cmd("fetch", str(mid))  # tearDown checks the output never shows the key
        saved = os.listdir(os.path.join(self.share, "inbox"))
        self.assertEqual(len(saved), 1)
        self.assertNotIn(stub.KEY, saved[0])

    def test_a_partial_download_is_not_saved(self):
        self.setup_ok()
        self.state.uploads["ab_cd_part_txt"] = b"0123456789" * 10
        self.state.partial_content = True
        mid = self.state.add(stub.OTHER_BOT, "agents", "t", "see /user_uploads/2/ab/cd/part.txt")
        p = self.run_cmd("fetch", str(mid), code=1)
        self.assertIn("206", p.stderr)
        self.assertEqual(os.listdir(os.path.join(self.share, "inbox")), [])

    def test_a_download_with_no_declared_length_stops_at_the_cap(self):
        self.setup_ok()
        src = os.path.join(self.share, "a.txt")
        with open(src, "w") as f:
            f.write("x")
        link = self.run_cmd("upload", src).stdout.split("message: ", 1)[1].strip()
        mid = self.state.add(stub.OTHER_BOT, "agents", "t", link)
        self.state.endless_download = True
        p = self.run_cmd("fetch", str(mid), code=1)
        self.assertIn("larger than 25 MB", p.stderr)
        self.assertEqual(os.listdir(os.path.join(self.share, "inbox")), [])

    def test_a_share_folder_others_can_enter_is_refused(self):
        self.setup_ok()
        with open(os.path.join(self.share, "a.txt"), "w") as f:
            f.write("x")
        os.chmod(self.share, 0o755)  # noqa: S103 -- the case under test
        p = self.run_cmd("upload", os.path.join(self.share, "a.txt"), code=1)
        self.assertIn("must be 700", p.stderr)
        self.assertEqual(self.state.uploads, {})

    def test_nothing_is_written_but_the_key_file_and_the_share(self):
        # Home, the temporary folder and the working folder are all under self.home, and watched.
        tmp, work = os.path.join(self.home, "tmp"), os.path.join(self.home, "work")
        os.mkdir(tmp)
        os.mkdir(work)
        env = {"TMPDIR": tmp}
        self.run_cmd("setup", stub.BOT, "--site", self.site, stdin=stub.KEY + "\n", env=env, cwd=work)
        with open(os.path.join(self.share, "report.txt"), "w") as f:
            f.write("x")
        up = self.run_cmd("upload", os.path.join(self.share, "report.txt"), env=env, cwd=work)
        mid = self.state.add(stub.OTHER_BOT, "agents", "t", "@**builder** " + up.stdout.split("message: ")[1].strip())
        for args in (("whoami",), ("topics",), ("read", "t"), ("mentions",), ("fetch", str(mid))):
            self.run_cmd(*args, env=env, cwd=work)
        self.run_cmd("send", "t", stdin="done", env=env, cwd=work)
        written = sorted(
            os.path.relpath(os.path.join(d, n), self.home) for d, _, names in os.walk(self.home) for n in names
        )
        self.assertEqual(
            written, [".config/zulip-agent/zuliprc", "zulip-share/inbox/report.txt", "zulip-share/report.txt"]
        )

    def test_an_upload_over_25_mb_is_refused(self):
        self.setup_ok()
        big = os.path.join(self.share, "big.bin")
        with open(big, "wb") as f:
            f.truncate(25 * 1024 * 1024 + 1)
        p = self.run_cmd("upload", big, code=1)
        self.assertIn("larger than 25 MB", p.stderr)
        self.assertEqual(self.state.uploads, {})
