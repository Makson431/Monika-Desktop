import codecs
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from actions import is_file_request, run_command
from brain import ConnectionLost, InvalidReply
from file_editor import code_folders, create_python_file
from ide import open_pycharm
from project_packages import PackageSetupError, ProjectEnvironment
from settings import Settings


class FilesAndCode(unittest.TestCase):
    def setUp(self):
        self.editor = self.enterContext(patch("system_apps.open_editor"))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "Generated Code"
        self.cancel = threading.Event()
        self.requests = []
        project_setup = patch("actions.prepare_project", return_value=ProjectEnvironment(
            self.root, self.root / ".venv" / "Scripts" / "python.exe"
        ))
        self.project_setup = project_setup.start()
        self.addCleanup(project_setup.stop)

    def command(self, text):
        return run_command(text, Settings(), None, cancel=self.cancel)

    def ollama(self, result, before_reply=None, status=200):
        real_client = httpx.AsyncClient
        if "filename" in result:
            result = {"packages": [], **result}

        def respond(request):
            self.requests.append(json.loads(request.content))
            if before_reply:
                before_reply()
            return httpx.Response(status, json={
                "done": True, "done_reason": "stop",
                "message": {"content": json.dumps(result, ensure_ascii=False)},
            })

        return patch("file_editor.httpx.AsyncClient", side_effect=lambda **kwargs: real_client(
            transport=httpx.MockTransport(respond), **kwargs
        ))

    def test_text_files_can_be_created_read_replaced_and_appended_by_path(self):
        folder = self.root / "Новая папка"
        path = folder / "пример.txt"
        self.command(f'Создай папку "{folder}"')
        self.command(f'Создай файл "{path}": Привет')
        self.assertIn("Привет", self.command(f'Прочитай файл "{path}"').text)
        self.command(f'Запиши в файл "{path}": Новый текст')
        self.command(f'Добавь в файл "{path}": Вторая строка')
        self.editor.assert_called_once_with(path.resolve())
        self.assertEqual(path.read_text("utf-8"), "Новый текст\nВторая строка")
        self.assertIn(path.name, self.command(f'Покажи файлы в папке "{folder}"').text)
        with self.assertRaises(FileExistsError):
            self.command(f'Создай файл "{path}": Не заменять')
        self.assertEqual(path.read_text("utf-8"), "Новый текст\nВторая строка")

    def test_large_binary_files_can_be_copied_moved_renamed_and_deleted(self):
        original = self.root / "Исходник.bin"
        payload = bytes(range(256)) * 1000
        original.write_bytes(payload)
        copied = self.root / "Копии" / "копия.bin"
        moved = self.root / "Архив" / "данные.bin"
        self.command(f'Скопируй файл "{original}" в "{copied}"')
        self.assertEqual(copied.read_bytes(), payload)
        self.command(f'Перемести файл "{copied}" в "{moved}"')
        self.assertFalse(copied.exists())
        self.command(f'Переименуй файл "{moved}" в renamed.bin')
        renamed = moved.with_name("renamed.bin")
        self.assertEqual(renamed.read_bytes(), payload)
        self.command(f'Удали файл "{renamed}"')
        self.assertFalse(renamed.exists())
        self.assertEqual(original.read_bytes(), payload)

    def test_editor_failure_preserves_created_file(self):
        path = self.root / "example.cmd"
        self.editor.side_effect = OSError("no editor")
        with patch("system_apps.open_default", side_effect=AssertionError):
            reply = self.command(f'Создай файл "{path}": hello')
        self.assertIn("не удалось", reply.text)
        self.assertEqual(path.read_text("utf8"), "hello")

    def test_file_edit_saves_without_review_and_preserves_utf16(self):
        path = self.root / "Текст.txt"
        path.write_bytes(codecs.BOM_UTF16_LE + "Привет\r\n".encode("utf-16-le"))
        with self.ollama({"content": "Новый текст\n"}), patch(
            "file_editor.review", side_effect=AssertionError("Подтверждение не требуется")
        ):
            self.command(f'Измени файл "{path}": замени приветствие')
        self.assertEqual(path.read_bytes(), codecs.BOM_UTF16_LE + "Новый текст\r\n".encode("utf-16-le"))
        payload = json.loads(self.requests[0]["messages"][1]["content"])
        self.assertEqual(payload["original"], "Привет\r\n")

    def test_edit_does_not_overwrite_a_file_changed_during_generation(self):
        path = self.root / "file.txt"
        path.write_text("Before", encoding="utf-8")
        with self.ollama({"content": "Generated"}, before_reply=lambda: path.write_text("External", encoding="utf-8")):
            with self.assertRaisesRegex(ValueError, "изменился"):
                self.command(f'Измени файл "{path}": обнови текст')
        self.assertEqual(path.read_text("utf-8"), "External")

    def test_python_edit_rejects_broken_code_before_saving(self):
        path = self.root / "valid.py"
        path.write_text("print('original')\n", encoding="utf-8")
        with self.ollama({"content": "return 1\n"}), self.assertRaises(InvalidReply):
            self.command(f'Измени файл "{path}": добавь функцию')
        self.assertEqual(path.read_text("utf-8"), "print('original')\n")

    def test_search_can_use_a_folder_or_all_disks(self):
        folder = self.root / "nested"
        folder.mkdir()
        path = folder / "Report.PY"
        path.touch()
        (folder / "other.txt").touch()
        self.assertIn(str(path), self.command(f'Найди файл *.py в папке "{self.root}"').text)
        with patch("filesystem.disk_roots", return_value=[self.root]):
            reply = self.command("Найди файл report.py")
        self.assertIn(str(path), reply.text)
        self.assertNotIn("other.txt", reply.text)

    def test_symbolic_link_deletion_keeps_target(self):
        path = self.root / "target.txt"
        path.write_text("Keep", encoding="utf-8")
        link = self.root / "link.txt"
        try:
            link.symlink_to(path)
        except OSError:
            self.skipTest("Windows не разрешила создать тестовую символическую ссылку")
        self.command(f'Удали файл "{link}"')
        self.assertFalse(link.is_symlink())
        self.assertEqual(path.read_text("utf-8"), "Keep")

    def test_cancelled_file_command_has_no_side_effects(self):
        path = self.root / "cancelled.txt"
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            self.command(f'Создай файл "{path}": Не создавать')
        self.assertFalse(path.exists())

    def test_write_code_creates_unique_named_file_and_opens_it_in_pycharm(self):
        self.output.mkdir()
        original = self.output / "calculator.py"
        original.write_text("original\n", encoding="utf-8")
        content = "def add(a, b):\n    return a + b\n"
        with self.ollama({"filename": "calculator.py", "content": content}), patch(
            "file_editor.code_folders", return_value=[self.output]
        ), patch("actions.open_pycharm") as open_ide:
            reply = self.command("Моника, напиши код для калькулятора")
        created = self.output / "calculator_2.py"
        self.assertEqual(created.read_text("utf-8"), content)
        self.assertEqual(original.read_text("utf-8"), "original\n")
        self.assertIn(str(created), reply.text)
        open_ide.assert_called_once_with(created)
        request = json.loads(self.requests[0]["messages"][1]["content"])
        self.assertEqual(request["request"], "для калькулятора")
        self.project_setup.assert_called_once_with(created, self.cancel, packages=(), progress=None,
                                                   confirm=None, always=False)

    def test_generated_filename_cannot_escape_output_folder(self):
        with self.ollama({"filename": "../../CON.py", "content": "print('test')\n"}), patch(
            "file_editor.code_folders", return_value=[self.output]
        ):
            created = create_python_file("тест", self.cancel)
        self.assertEqual(created.path, self.output / "code_CON.py")
        self.assertEqual(list(self.root.glob("*.py")), [])

    def test_invalid_generated_python_does_not_create_a_file_or_open_ide(self):
        with self.ollama({"filename": "broken.py", "content": "def broken(:\n"}), patch(
            "file_editor.code_folders", return_value=[self.output]
        ), patch("actions.open_pycharm") as open_ide:
            with self.assertRaises(InvalidReply):
                self.command("Напиши код для теста")
        self.assertFalse(self.output.exists())
        open_ide.assert_not_called()

    def test_cancellation_after_generation_prevents_creation(self):
        async def generate(task):
            self.cancel.set()
            return "cancelled.py", "print('test')\n", ()

        with patch("file_editor._generate_python", side_effect=generate), patch(
            "file_editor.code_folders", return_value=[self.output]
        ), patch("actions.open_pycharm") as open_ide:
            with self.assertRaises(InterruptedError):
                self.command("Напиши код для теста")
        self.assertFalse(self.output.exists())
        open_ide.assert_not_called()

    def test_code_survives_missing_pycharm_and_reply_contains_saved_path(self):
        with self.ollama({"filename": "hello.py", "content": "print('Hello')\n"}), patch(
            "file_editor.code_folders", return_value=[self.output]
        ), patch("actions.open_pycharm", side_effect=OSError("PyCharm не установлен")):
            reply = self.command("/код приветствие")
        self.assertTrue((self.output / "hello.py").is_file())
        self.assertIn(str(self.output / "hello.py"), reply.text)
        self.assertIn("Не удалось открыть PyCharm", reply.text)
        self.editor.assert_called_once_with(self.output / "hello.py")

    def test_code_creation_tries_next_disk_when_first_is_not_writable(self):
        blocked = self.root / "blocked"
        blocked.write_text("Not a directory", encoding="utf-8")
        with self.ollama({"filename": "hello.py", "content": "print('Hello')\n"}), patch(
            "file_editor.code_folders", return_value=[blocked, self.output]
        ):
            created = create_python_file("приветствие", self.cancel)
        self.assertEqual(created.path.parent, self.output)
        self.assertEqual(blocked.read_text("utf-8"), "Not a directory")

    def test_output_disks_are_ranked_by_free_space(self):
        first, second = self.root / "first", self.root / "second"
        with patch("file_editor.disk_roots", return_value=[first, second]), patch(
            "file_editor.shutil.disk_usage", side_effect=lambda path: SimpleNamespace(
                free=(10 if path == first else 20) * 1024 * 1024
            )
        ):
            self.assertEqual(code_folders(), [second / "MonikaCode", first / "MonikaCode"])

    def test_connection_errors_do_not_leave_created_files(self):
        def unavailable(request):
            raise httpx.ConnectError("Unavailable", request=request)

        real_client = httpx.AsyncClient
        with patch("file_editor.httpx.AsyncClient", side_effect=lambda **kwargs: real_client(
            transport=httpx.MockTransport(unavailable), **kwargs
        )), patch("file_editor.code_folders", return_value=[self.output]):
            with self.assertRaises(ConnectionLost):
                create_python_file("калькулятор", self.cancel)
        self.assertFalse(self.output.exists())

    def test_incomplete_commands_explain_syntax_without_starting_generation(self):
        with patch("actions.create_python_file") as create:
            self.assertIn("Что должна делать", self.command("Напиши код").text)
            create.assert_not_called()
        self.assertIn("без дополнительных подтверждений", self.command("/файлы").text)
        self.assertTrue(is_file_request('Запиши в файл "D:\\a.txt": текст'))
        self.assertFalse(is_file_request("Что такое файл?"))

    def test_pycharm_receives_file_as_one_argument(self):
        path = self.root / "Code Folder" / "app.py"
        launcher = Path("C:/Program Files/JetBrains/PyCharm/bin/pycharm64.exe")
        with patch("ide.find_pycharm", return_value=launcher), patch("ide.subprocess.Popen") as process:
            open_pycharm(path)
        process.assert_called_once_with([str(launcher), str(path)], shell=False)

    def test_generated_package_list_is_forwarded_to_project_setup(self):
        with self.ollama({"filename": "game.py", "content": "import pygame\n", "packages": ["pygame"]}), patch(
            "file_editor.code_folders", return_value=[self.output]
        ), patch("actions.open_pycharm"):
            self.command("Напиши код игры на pygame")
        self.project_setup.assert_called_once_with(
            self.output / "game.py", self.cancel, packages=("pygame",), progress=None,
            confirm=None, always=False
        )

    def test_failed_package_install_keeps_code_and_reports_failure(self):
        self.project_setup.side_effect = PackageSetupError("PyPI недоступен")
        with self.ollama({"filename": "game.py", "content": "import pygame\n", "packages": ["pygame"]}), patch(
            "file_editor.code_folders", return_value=[self.output]
        ), patch("actions.open_pycharm") as ide:
            reply = self.command("Напиши код игры на pygame")
        self.assertTrue((self.output / "game.py").is_file())
        self.assertIn("Установка зависимостей не завершена", reply.text)
        self.assertIn("PyPI недоступен", reply.text)
        ide.assert_called_once_with(self.output / "game.py")

    def test_existing_project_package_command_is_handled_locally(self):
        reply = self.command(f'Установи зависимости для проекта "{self.root}"')
        self.project_setup.assert_called_once_with(self.root, self.cancel, progress=None, confirm=None)
        self.assertIn("Окружение проекта готово", reply.text)
        self.assertTrue(is_file_request(f'/пакеты "{self.root}"'))

    def test_python_write_sets_up_dependencies_after_saving_source(self):
        path = self.root / "new_project" / "game.py"

        def setup(target, cancel, **kwargs):
            self.assertEqual(target, path)
            self.assertIn("import pygame", target.read_text("utf-8"))
            return ProjectEnvironment(path.parent, path.parent / ".venv" / "Scripts" / "python.exe", ("pygame",))

        with patch("filesystem.prepare_project", side_effect=setup):
            reply = self.command(f'Запиши в файл "{path}": import pygame')
        self.assertIn("Пакеты готовы: pygame", reply.text)
        self.editor.assert_called_once_with(path.resolve())
