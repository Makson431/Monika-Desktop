import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from collections import deque
from pathlib import Path
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import brain
import ide
from file_editor import Change, Document, commit_changes
from project_edits import explain, propose
from project_index import Project, safe_path
from project_ui import ProjectWindow, ReviewBatch, CHECK


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.stop = threading.Event()
        self.a = self.root / "a.py"
        self.b = self.root / "b.py"
        self.a.write_bytes(b'\xef\xbb\xbf# header\ndef inc(x):\r\n    return x + 1\r\n# footer\n')
        self.b.write_bytes(b'class Fact:\n    def apply(self, x):\n        return x\n')

    def index(self):
        return Project(self.root, self.stop)

    def test_skip_links_secrets_and_cache(self):
        (self.root / ".env").write_text("private")
        (self.root / "unsafe.py").write_text('password = "example"')
        (self.root / "secret.py").write_text('x = 0')
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules/tmp.py").write_text("a = 1")
        (self.root / "bad.py").write_text("def ?")
        (self.root / "site.ts").write_text("export function helper(x) {}")
        if os.name == "posix":
            (self.root / "linked.py").symlink_to(self.a)
            (self.root / "loop").symlink_to(self.root)
        p = self.index()
        self.assertEqual(set(p.files), {"a.py", "b.py", "bad.py", "site.ts"})
        self.assertTrue(p.files["bad.py"].problem)
        self.assertEqual(next(p.search("helper"))[1].name, "helper")
        self.assertEqual(next(p.search("apply"))[1].name, "Fact.apply")
        for path in ("../a.py", self.a, ".git/data.py", "secret.py", "a.py:stream.py"):
            with self.assertRaises((ValueError, OSError)):
                safe_path(self.root, path)

    def test_trace_context_local_fallback(self):
        trace = '  File "C:\\work\\b.py", line 3, in apply\nIndexError: list index out of range'
        p = self.index()
        self.assertEqual(list(p.trace_locations(trace)), [("b.py", 3)])
        self.assertEqual(len(p.excerpts(trace, budget=15)[0]), 15)
        with patch("brain.ask", side_effect=brain.ConnectionLost) as ask:
            reply = explain(p, trace, (), self.stop)
            self.assertIn("индекс", reply)
            self.assertIn("return x", ask.call_args.args[1][-1]["content"])
            self.assertNotIn("# header", ask.call_args.args[1][-1]["content"])
            with self.assertRaises(ValueError):
                explain(p, "token = test", (), self.stop)
            ask.assert_called_once()

    def test_selected_symbol_and_undo_preserve_bytes(self):
        before = self.a.read_bytes()
        p = self.index()
        with patch("file_editor._file_request", return_value={"content": "def inc(x):\n    return 1 + x"}) as ask:
            changes = propose(p, [next(p.search("inc"))], "Упрости", self.stop)
        self.assertNotIn("header", ask.call_args.args[1]["original"])
        self.assertEqual(self.a.read_bytes(), before)
        self.assertIn("+    return 1 + x", changes[0].diff())
        undo = commit_changes(self.root, changes)
        self.assertEqual(self.a.read_bytes(), before.replace(b"x + 1", b"1 + x"))
        with self.assertRaises(ValueError):
            p.load("a.py")
        commit_changes(self.root, undo)
        self.assertEqual(self.a.read_bytes(), before)

    def test_tests_new_only_and_undo(self):
        text = ("import unittest\nfrom a import inc\nclass Test(unittest.TestCase):\n"
                "    def test_inc(self):\n        self.assertEqual(inc(2), 3)\n")
        p = self.index()
        args = (p, [("a.py", None)], "", self.stop, True)
        with patch("file_editor._file_request", return_value={"content": text}):
            changes = propose(*args)
        target = self.root / "test_a_monika.py"
        self.assertFalse(target.exists())
        undo = commit_changes(self.root, changes)
        with self.assertRaises(FileExistsError):
            propose(*args)
        self.assertEqual(target.read_text(), text)
        commit_changes(self.root, undo)
        self.assertFalse(target.exists())
        with patch("file_editor._file_request", return_value={"content": "x = 1"}):
            with self.assertRaises(brain.InvalidReply):
                propose(*args)

    def test_multi_file_conflict_before_first_write(self):
        original = self.a.read_bytes()
        with patch("file_editor._file_request", side_effect=[{"content": "a = 2"}, {"content": "b = 3"}]):
            changes = propose(self.index(), [("a.py", None), ("b.py", None)], "измени", self.stop)
        self.assertEqual(len(changes), 2)
        self.b.write_text("changed")
        with self.assertRaises(ValueError):
            commit_changes(self.root, changes)
        self.assertEqual(self.a.read_bytes(), original)
        self.assertEqual(self.b.read_text(), "changed")

    def test_rollback_on_write_error(self):
        changes = [Change(f.name, f.read_bytes(), b"x = 1", f.read_text(), "x = 1") for f in (self.a, self.b)]
        write = Document.write_bytes

        def fail_second(doc, raw):
            if doc.path == self.b:
                raise OSError("test")
            write(doc, raw)
        with patch.object(Document, "write_bytes", fail_second):
            with self.assertRaises(OSError):
                commit_changes(self.root, changes)
        self.assertEqual(self.a.read_bytes(), changes[0].before)
        self.assertEqual(self.b.read_bytes(), changes[1].before)

    @unittest.skipUnless(shutil.which("git"), "no git")
    def test_explicit_git_and_vscode(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.assertIn("a.py", ide.git_status(self.root))
        self.assertFalse((self.root / ".git/index").exists())
        with (self.root / ".git/config").open("a") as out:
            out.write('\n[filter "custom"]\n')
        with self.assertRaises(ValueError):
            ide.git_status(self.root)
        with patch("ide.find_vscode", return_value="code"), patch("ide.subprocess.Popen") as proc:
            ide.open_symbol(self.a, 2)
            proc.assert_called_once_with(["code", "--reuse-window", "--goto", f"{self.a}:2"], shell=False)

    def test_ui_async_index_and_review(self):
        app = QApplication.instance() or QApplication([])
        ui = ProjectWindow(None, deque(maxlen=5))
        ui.load(self.root)
        end = time.monotonic() + 3
        while ui.busy and time.monotonic() < end:
            QTest.qWait(20)
        self.assertIn("a.py", ui.project.files)
        first = ui.tree.topLevelItem(0)
        first.setExpanded(True)
        first.child(0).setCheckState(0, CHECK)
        self.assertEqual(ui.chosen["a.py"].name, "inc")
        first.setCheckState(0, CHECK)
        self.assertIsNone(ui.chosen["a.py"])
        review = ReviewBatch(ui, [Change("a.py", b"a", b"b", "a", "b")], False)
        review.reject()
        ui.reject()
        ui.deleteLater()
        app.processEvents()
