"""Tests for omp-picker.py session parsing.

Run from the repo root:  python3 -m unittest discover -s ompPicker/tests

The picker file name has a hyphen, so it is loaded by path. Importing it
has no side effects (main() only runs under __main__), and every test
passes an explicit title cache / temp file so nothing under ~/.waveterm
or ~/.omp is read or written.
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

PICKER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "..", "bin", "omp-picker.py")
_spec = importlib.util.spec_from_file_location("omp_picker", PICKER)
picker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(picker)


def write_session(dirpath, lines, name="session.jsonl"):
    path = os.path.join(dirpath, name)
    with open(path, "w") as fh:
        for line in lines:
            fh.write(line if isinstance(line, str) else json.dumps(line))
            fh.write("\n")
    return path


def message(role, text, **extra):
    rec = {"type": "message",
           "message": {"role": role,
                       "content": [{"type": "text", "text": text}]}}
    rec.update(extra)
    return rec


class ParseSessionTest(unittest.TestCase):
    def test_well_formed_session(self):
        with tempfile.TemporaryDirectory() as d:
            path = write_session(d, [
                {"type": "session", "id": "abc123", "title": "Hello",
                 "cwd": "/tmp/proj"},
                message("user", "first prompt"),
                message("assistant", "answer"),
            ])
            row = picker.parse_session(path, _title_cache={})
            self.assertEqual(row["id"], "abc123")
            self.assertEqual(row["title"], "Hello")
            self.assertEqual(row["cwd"], "/tmp/proj")
            self.assertEqual(row["first_user"], "first prompt")

    def test_malformed_records_are_skipped_not_fatal(self):
        # One bad line must not kill the whole listing: valid JSON that
        # is not an object, and non-string id/title/cwd/text fields.
        with tempfile.TemporaryDirectory() as d:
            path = write_session(d, [
                '["title", "timestamp", "session_exit"]',
                '"just a string"',
                "42",
                {"type": "session", "id": 123, "title": 456, "cwd": 789},
                {"type": "message", "message": {"role": "user", "content": [
                    {"type": "text", "text": 42},
                    {"type": "text", "text": "real prompt"}]}},
                message("assistant", "answer",
                        timestamp="2026-12-22T00:00:00Z"),
                {"type": "title_change", "title": 999},
            ])
            row = picker.parse_session(path, _title_cache={})
            self.assertIsNotNone(row)
            self.assertEqual(row["id"], "")
            self.assertEqual(row["title"], "")
            self.assertEqual(row["cwd"], "")
            self.assertEqual(row["first_user"], "real prompt")

    def test_no_assistant_text_is_not_a_conversation(self):
        with tempfile.TemporaryDirectory() as d:
            path = write_session(d, [
                {"type": "session", "id": "abc"},
                message("user", "anyone there?"),
            ])
            self.assertIsNone(picker.parse_session(path, _title_cache={}))

    def test_corrupt_title_cache_entry_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            path = write_session(d, [
                {"type": "session", "id": "abc", "title": "Head title"},
                message("user", "hi"),
                message("assistant", "hello"),
            ])
            for cache in ({path: "junk"},
                          {path: {"offset": "junk", "title": 42}},
                          {path: {"offset": -5, "title": None}}):
                row = picker.parse_session(path, _title_cache=dict(cache))
                self.assertEqual(row["title"], "Head title")


class ForkBriefTest(unittest.TestCase):
    def test_malformed_records_are_skipped_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            path = write_session(d, [
                '["timestamp"]',
                message("user", "before the fork",
                        timestamp="2026-01-01T00:00:00Z"),
                message("user", "fix the flaky test please now",
                        timestamp="2026-01-02T00:00:00Z"),
            ])
            self.assertEqual(
                picker.fork_brief(path, "2026-01-01T12:00:00Z"),
                "fix the flaky test please")


class SessionExitTimeTest(unittest.TestCase):
    def test_malformed_records_are_skipped_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            path = write_session(d, [
                '["session_exit"]',
                {"type": "custom", "customType": "session_exit",
                 "timestamp": 12345},
                {"type": "custom", "customType": "session_exit",
                 "timestamp": "2026-01-02T03:04:05Z"},
            ])
            self.assertIsNotNone(picker._session_exit_time(path))


class CliArgsTest(unittest.TestCase):
    def run_main(self, argv):
        # load_rows is the first thing the interactive picker path (and
        # --list) touches; failing loudly there proves a rejected argv
        # never falls through to the picker.
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["omp-picker.py"] + argv), \
                mock.patch.object(
                    picker, "load_rows",
                    side_effect=AssertionError("picker/list reached")), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            picker.main()
        return out.getvalue(), err.getvalue()

    def test_unknown_or_malformed_args_are_usage_errors(self):
        for argv in (["--bogus"], ["positional"], ["--raw"],
                     ["--star-toggle"], ["--rename"],
                     ["--list", "--bogus"], ["--header", "extra"],
                     ["--fork", "/tmp/a.jsonl", "extra"], ["--delete"]):
            with self.subTest(argv=argv):
                with self.assertRaises(SystemExit) as cm:
                    self.run_main(argv)
                self.assertEqual(cm.exception.code, 2)

    def test_usage_error_goes_to_stderr(self):
        err = io.StringIO()
        with mock.patch.object(sys, "argv", ["omp-picker.py", "--bogus"]), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                picker.main()
        self.assertIn("unrecognized arguments: --bogus", err.getvalue())
        self.assertIn("usage: omp-picker.py", err.getvalue())

    def test_help_prints_usage_without_opening_picker(self):
        for argv in (["-h"], ["--help"]):
            out, err = self.run_main(argv)
            self.assertIn("usage: omp-picker.py", out)
            self.assertEqual(err, "")

    def test_known_modes_still_dispatch(self):
        # The exact forms the fzf binds and install.sh use must keep
        # working under the strict validation.
        with mock.patch.object(sys, "argv",
                               ["omp-picker.py", "--sort-next"]), \
                mock.patch.object(picker, "sort_next") as sort_next:
            picker.main()
        sort_next.assert_called_once_with()

        with mock.patch.object(sys, "argv",
                               ["omp-picker.py", "--delete",
                                "/tmp/a.jsonl", "/tmp/b.jsonl"]), \
                mock.patch.object(picker, "delete_session",
                                  return_value=("ok", None)) as delete:
            picker.main()
        self.assertEqual(delete.call_count, 2)


if __name__ == "__main__":
    unittest.main()
