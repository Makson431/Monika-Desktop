import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from code_requests import editor_request
from conversation import respond
from ide import open_vscode
from intents import Intent
from project_packages import ProjectEnvironment
from settings import Settings


class CodeEditorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cfg = Settings(code_directory=str(self.root / "Мой проект & файлы"))
        self.token = threading.Event()
        self.view = Mock(return_value=True)
        self.launch = self.enterContext(patch("actions.open_vscode"))
        self.env = self.enterContext(patch("actions.prepare_project", return_value=ProjectEnvironment(
            self.root, self.root / "python")))
        self.enterContext(patch("conversation.classify", side_effect=AssertionError("только локальный разбор")))

    def send(self, line, **opts):
        return respond(line, self.cfg, None, self.token, preview=self.view, **opts)

    def test_explicit_aliases_and_explanations(self):
        for phrase in ("Моника, напиши в VS Code калькулятор", "Моника, напиши вис-код-калькулятор.", "Напиши код калькулятор через VSCodr",
                       "Открой Visual Studio Code и напиши программу калькулятор",
                       "Можешь написать скрипт калькулятор в ви эс код?",
                       "В вс код создай скрипт на Python калькулятор",
                       "Создай программу калькулятор и открой в VSCode"):
            with self.subTest(phrase=phrase):
                self.assertEqual(editor_request(phrase), Intent("code", "калькулятор", editor="vscode"))
        for phrase in ("Не надо писать в VS Code", "Как создать файл в VS Code?",
                       "Объясни, как создавать код в VS Code", "«Напиши в VS Code программу»"):
            self.assertIsNone(self.send(phrase))
        self.assertIsNone(editor_request('Запомни «напиши в VS Code калькулятор»'))
        self.launch.assert_not_called()

    def test_approval_then_followup_reuses_editor(self):
        first = self.send("Напиши код в VSCode")
        self.assertEqual(first.pending.intent.editor, "vscode")
        with patch("file_editor._generate_python", return_value=("main.py", "print(2)\n", ())):
            created = self.send("Умножение чисел", pending=first.pending)
        path = Path(created.resource)
        self.assertEqual(path.parent, Path(self.cfg.code_directory))
        self.assertEqual(path.read_text(encoding="utf-8"), "print(2)\n")
        self.assertIn("VS Code", created.reply.text)
        self.launch.assert_called_once_with(path)
        prompt = self.send("Теперь добавь в него ввод числа", resource=created.resource, resource_editor=created.editor)
        self.assertEqual(prompt.pending.field, "confirm")
        with patch("conversation.generate_file", return_value="print(int(input()) * 2)\n"):
            changed = self.send("Да", pending=prompt.pending)
        self.assertEqual(changed.editor, "vscode")
        self.assertIn("input", path.read_text(encoding="utf-8"))
        self.assertEqual(self.view.call_count, 2)
        self.assertEqual(self.launch.call_count, 2)

    def test_default_and_reject_no_io(self):
        self.cfg.editor = "vscode"
        self.cfg.save(self.root)
        self.assertEqual(Settings.load(self.root), self.cfg)
        self.view.return_value = False
        with patch("file_editor._generate_python", return_value=("main.py", "print(2)\n", ())):
            reply = self.send("Создай скрипт проверки чисел")
        self.assertIn("Отменила", reply.reply.text)
        self.assertFalse(Path(self.cfg.code_directory).exists())
        self.launch.assert_not_called()
        self.env.assert_not_called()

    def test_review_race_preserves_external_edit(self):
        path = self.root / "main.py"
        path.write_text("pass", encoding="utf-8")
        prompt = self.send(f'Исправь в VS Code файл "{path}": добавь main')
        self.view.side_effect = lambda *_: path.write_text("print(3)", encoding="utf-8")
        with patch("conversation.generate_file", return_value="print(1)"):
            with self.assertRaisesRegex(ValueError, "изменился"):
                self.send("да", pending=prompt.pending)
        self.assertEqual(path.read_text(encoding="utf-8"), "print(3)")
        self.launch.assert_not_called()

    def test_open_project_requires_confirmation(self):
        prompt = self.send(f'Открой в VS Code папку "{self.root}"')
        self.launch.assert_not_called()
        self.send("да", pending=prompt.pending)
        self.launch.assert_called_once_with(self.root)
        self.assertEqual(self.send("Открой его в VS Code").pending.field, "path")

    def test_spaces_and_shell_metacharacters_use_one_argument(self):
        path = self.root / "ёж & (main).py"
        path.touch()
        launcher = self.root / ("Code.exe" if os.name == "nt" else "code")
        with patch("ide.find_vscode", return_value=launcher), patch("ide.subprocess.Popen") as popen:
            open_vscode(path)
            popen.assert_called_once_with([str(launcher), "--reuse-window", str(path)], shell=False)
            open_vscode(self.root)
            popen.assert_called_with([str(launcher), "--new-window", str(self.root)], shell=False)

    def test_bundled_vsix_matches_its_sources(self):
        from zipfile import ZipFile
        root = Path(__file__).resolve().parents[1]
        with ZipFile(root / "Windows" / "Monika-Code.vsix") as package:
            self.assertIsNone(package.testzip())
            for name in ("extension.js", "generation.js", "package.json"):
                with self.subTest(name=name):
                    data = package.read("extension/" + name).decode().replace("\r\n", "\n")
                    self.assertEqual(data, (root / "vscode" / name).read_text(encoding="utf-8"))

    def test_missing_editor_keeps_saved_code(self):
        self.launch.side_effect = OSError("проверь PATH")
        with patch("file_editor._generate_python", return_value=("main.py", "print(2)\n", ())):
            result = self.send("Напиши в VS Code программу проверки чисел")
        self.assertTrue(Path(result.resource).is_file())
        self.assertIn("PATH", result.reply.text)
