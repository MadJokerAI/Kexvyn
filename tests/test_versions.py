"""packaging/check_versions.py: tells when a program inside Kexvyn is outdated. No internet is used here."""
import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parent.parent / "packaging" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


versions, build = load("check_versions"), load("build")

# as on exiftool.org: the newest first
CHANGES = """<a name='v13.72'><b>Dec. 30, 2026 - Version 13.72</b></a>
<ul><li>Security update</ul>
<a name='v13.68'><b>Dec. 10, 2026 - Version 13.68</b></a> <span class=grn>(production release)</span>
<ul><li>Security update</ul>
<a name='v13.66'><b>Dec. 6, 2026 - Version 13.66</b></a> <span class=grn>(production release)</span>
<ul><li>New tags</ul>"""


class VersionsTest(unittest.TestCase):
    def test_versions_are_compared_as_numbers(self):
        self.assertLess(versions.numbers("13.7"), versions.numbers("13.68"))
        self.assertEqual(versions.numbers("9.1"), versions.numbers("9.1.0"))

    def test_exiftool_only_production_releases_count(self):
        self.assertEqual(versions.exiftool_news(CHANGES, "13.59"), ("13.68", True))
        self.assertEqual(versions.exiftool_news(CHANGES, "13.68"), ("13.68", False))

    def test_what_it_says(self):
        self.assertEqual(versions.line("A", "1.2", ("1.2.0", "why")), "A 1.2: up to date")
        self.assertEqual(versions.line("A", "1.3", ("1.2", "")), "A 1.3: up to date")  # newer than the website's
        self.assertEqual(versions.line("A", "1.2", ("1.10", "why")), "A 1.2: OUTDATED, the newest is 1.10 (why)")

    def test_no_internet_is_no_reason_to_stop(self):
        with patch.object(versions, "read", side_effect=OSError("no internet")), patch("builtins.print") as said:
            versions.check()
        self.assertEqual(len(said.call_args_list), len(versions.PROGRAMS))
        for call in said.call_args_list:
            self.assertIn("could not be checked", call.args[0])

    def test_the_build_goes_on_when_the_check_crashes(self):
        with patch.object(build.subprocess, "run", return_value=Mock(returncode=139, stdout="")), patch("builtins.print"):
            self.assertIn("stopped with code 139", build.check_versions())
        with patch.object(build.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 120)), patch("builtins.print"):
            self.assertIn("Could not be checked", build.check_versions())


if __name__ == "__main__":
    unittest.main()
