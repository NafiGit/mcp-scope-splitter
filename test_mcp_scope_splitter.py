import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import mcp_scope_splitter as splitter

ROOT = Path(__file__).resolve().parent
TODO = ROOT / "examples" / "todo-tools.json"


def kind(name, description="", **hints):
    return splitter.classify({"name": name, "description": description, "annotations": hints})[0]


def run(*args):
    return subprocess.run(
        [sys.executable, str(ROOT / "mcp_scope_splitter.py"), *map(str, args)],
        capture_output=True,
        text=True,
    )


class ClassificationTests(unittest.TestCase):
    def test_annotations_beat_verbs(self):
        self.assertEqual(kind("delete_cache", readOnlyHint=True), "read")
        self.assertEqual(kind("get_thing", destructiveHint=True), "destructive")
        self.assertEqual(kind("get_thing", readOnlyHint=False, destructiveHint=False), "write")
        self.assertEqual(kind("remove_tag", destructiveHint=False), "write")

    def test_contradictory_annotations_take_cautious_side(self):
        self.assertEqual(kind("x", readOnlyHint=True, destructiveHint=True), "destructive")

    def test_not_read_only_without_destructive_hint(self):
        self.assertEqual(kind("create_todo", readOnlyHint=False), "write")
        self.assertEqual(kind("frobnicate", readOnlyHint=False), "unknown")
        self.assertEqual(kind("get_token", readOnlyHint=False), "unknown")

    def test_verb_inference(self):
        for name in ("get_a", "listTodos", "search-notes", "todos.read", "query", "fetchURL"):
            self.assertEqual(kind(name), "read", name)
        for name in ("create_a", "addItem", "update_a", "edit_a", "move_a", "schedule_a",
                     "complete_a", "send_a", "add_to_list"):
            self.assertEqual(kind(name), "write", name)
        self.assertEqual(kind("todos", "Lists every to-do."), "read")

    def test_destructive(self):
        for name in ("delete_a", "removeItem", "drop_table", "purge", "get_or_delete"):
            self.assertEqual(kind(name), "destructive", name)
        self.assertEqual(kind("cleanup", "Permanently deletes old files."), "destructive")
        self.assertEqual(kind("sync", "Fetches items and removes stale ones."), "destructive")
        self.assertEqual(kind("update_list", "Remove every entry."), "destructive")

    def test_unknown_stays_unknown(self):
        self.assertEqual(kind("frobnicate"), "unknown")
        self.assertEqual(kind("todos", "Manage your to-dos."), "unknown")
        self.assertEqual(kind("getaway"), "unknown")

    def test_mixed_names_are_not_guessed(self):
        for name in ("get_or_create", "schedule_get", "list_add", "todo_list_create"):
            self.assertEqual(kind(name), "unknown", name)


class ReportTests(unittest.TestCase):
    def test_write_only_excludes_read_destructive_and_unknown(self):
        report = splitter.audit(
            [{"name": n} for n in ("list_a", "create_a", "delete_a", "frobnicate")]
        )
        self.assertEqual(report["proposals"]["write_only"]["tools"], ["create_a"])
        self.assertEqual(len(report["proposals"]["full"]["tools"]), 4)
        self.assertEqual(
            {w["code"] for w in report["warnings"]},
            {"mixed_access", "destructive_tools", "unknown_tools"},
        )

    def test_pagination_warning(self):
        report = splitter.audit({"tools": [], "nextCursor": "abc"})
        self.assertEqual([w["code"] for w in report["warnings"]], ["partial_list"])

    def test_report_escapes_control_characters(self):
        text = splitter.format_report(splitter.audit([{"name": "get_\x1b[2J"}]))
        self.assertNotIn("\x1b", text)


class CliTests(unittest.TestCase):
    def write(self, text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "tools.json"
        path.write_text(text, encoding="utf-8")
        return path

    def test_fail_on_exit_codes(self):
        self.assertEqual(run(TODO).returncode, 0)
        self.assertEqual(run(TODO, "--fail-on", "full-access").returncode, 2)
        safe = ROOT / "examples" / "write-only-tools.json"
        self.assertEqual(run(safe, "--fail-on", "full-access").returncode, 0)

    def test_bad_input(self):
        cases = (
            "{not json",
            '{"nope": 1}',
            "[1]",
            '[{"description": "no name"}]',
            '[{"name": "a"}, {"name": "a"}]',
            '[{"name": "a", "annotations": {"readOnlyHint": "false"}}]',
        )
        for text in cases:
            result = run(self.write(text))
            self.assertEqual(result.returncode, 1, text)
            self.assertIn("error:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(run("no-such-file.json").returncode, 1)
        self.assertEqual(run(TODO, "--fail-on", "nonsense").returncode, 1)

    def test_json_shape(self):
        data = json.loads(run(TODO, "--json").stdout)
        self.assertEqual(set(data), {"counts", "mixed_access", "tools", "proposals", "warnings"})
        self.assertEqual(
            data["counts"],
            {"read": 1, "write": 2, "destructive": 1, "unknown": 0, "total": 4},
        )
        self.assertEqual(set(data["tools"][0]), {"name", "classification", "reason"})
        self.assertEqual(data["proposals"]["write_only"]["tools"], ["create_todo", "complete_todo"])


@unittest.skipUnless(shutil.which("node"), "node not installed")
class WebParityTests(unittest.TestCase):
    def test_page_logic_matches_python(self):
        page = (ROOT / "index.html").read_text(encoding="utf-8")
        logic = re.search(r'<script id="logic">(.*?)</script>', page, re.S).group(1)
        names = [
            "list_todos", "getTodos", "HTTPGet", "create_todo", "add_to_list", "delete_todo",
            "get_or_create", "schedule_get", "list_add", "todo_list_create", "get_schedule",
            "frobnicate", "todos", "sync", "cleanup", "constructor", "__proto__", "s3_put",
        ]
        descriptions = [
            "", "Lists things.", "Creates a thing.", "Permanently deletes things.",
            "Fetches items and removes stale ones.", "Reply to a thread.", "constructor",
        ]
        annotations = [{}] + [
            {k: v for k, v in (("readOnlyHint", r), ("destructiveHint", d)) if v is not None}
            for r in (None, True, False)
            for d in (None, True, False)
        ]
        tools = [
            {"name": n, "description": d, "annotations": a}
            for n in names for d in descriptions for a in annotations
        ]
        script = logic + (
            "\nconst tools = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
            "\nprocess.stdout.write(JSON.stringify(tools.map(classify)));"
        )
        result = subprocess.run(
            ["node", "-e", script], input=json.dumps(tools), capture_output=True, text=True, check=True
        )
        for tool, got in zip(tools, json.loads(result.stdout), strict=True):
            self.assertEqual(tuple(got), splitter.classify(tool), tool)


if __name__ == "__main__":
    unittest.main()
