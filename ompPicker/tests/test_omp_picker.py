"""Tests for omp-picker.py session parsing.

Run from the repo root:  python3 -m unittest discover -s ompPicker/tests

The picker file name has a hyphen, so it is loaded by path. Importing it
has no side effects (main() only runs under __main__), and every test
passes an explicit title cache / temp file so nothing under ~/.waveterm
or ~/.omp is read or written.
"""
import importlib.util
import json
import os
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
