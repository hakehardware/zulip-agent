"""The runnable zipapp: only the package's source goes in, and it reports the package's version."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from support import ROOT, SCRIPT

sys.path.insert(0, os.path.join(ROOT, "src"))
from zulip_agent import __version__


def _allowed(name: str) -> bool:
    return name == "__main__.py" or (name.startswith("zulip_agent/") and name.endswith((".py", "/")))


class BundleTest(unittest.TestCase):
    def test_the_bundle_under_test_holds_only_the_package_source(self):
        names = zipfile.ZipFile(SCRIPT).namelist()
        self.assertIn("zulip_agent/cli.py", names)
        for name in names:
            self.assertTrue(_allowed(name), name)

    def test_stray_files_and_links_in_src_are_left_out(self):
        with tempfile.TemporaryDirectory(prefix="za-tree-") as tree:
            shutil.copytree(
                os.path.join(ROOT, "src"), os.path.join(tree, "src"), ignore=shutil.ignore_patterns("__pycache__")
            )
            shutil.copytree(os.path.join(ROOT, "scripts"), os.path.join(tree, "scripts"))
            package = os.path.join(tree, "src", "zulip_agent")
            with open(os.path.join(tree, "src", ".env"), "w") as f:
                f.write("SECRET=not-for-the-bundle\n")
            with open(os.path.join(package, "notes.txt"), "w") as f:
                f.write("not source\n")
            os.symlink(os.path.join(tree, "src", ".env"), os.path.join(package, "linked.py"))
            out = os.path.join(tree, "zulip-agent")
            subprocess.run(
                [sys.executable, os.path.join(tree, "scripts", "build_zipapp.py"), out], check=True, capture_output=True
            )
            names = zipfile.ZipFile(out).namelist()
        self.assertIn("zulip_agent/cli.py", names)
        self.assertNotIn("zulip_agent/notes.txt", names)
        self.assertNotIn("zulip_agent/linked.py", names)
        self.assertFalse(any(".env" in n for n in names), names)

    def test_the_bundle_reports_the_package_version(self):
        p = subprocess.run([sys.executable, SCRIPT, "--version"], capture_output=True, text=True, check=True)
        self.assertEqual(p.stdout.strip(), f"zulip-agent {__version__}")
