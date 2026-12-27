import json
import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from brain import Reply
from conversation import respond
from file_editor import CreatedCode
from intents import Intent, Pending, parse_intent
from memory import Memory
from settings import Settings, MODEL, chat_model


def payload(action="chat", subject="", path="", target="", **extra):
    return json.dumps(dict(action=action, subject=subject, path=path, target=target, **extra))


class Conversation(unittest.TestCase):
    def setUp(self):
        self.editor = self.enterContext(patch("system_apps.open_editor"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.memory = Memory(self.root / "db.sqlite3")
        self.cancel = threading.Event()
        self.confirm = Mock(return_value=False)

    def send(self, text, **kwargs):
        return respond(text, Settings(), self.memory, self.cancel, confirm=self.confirm, **kwargs)

    def ollama(self, raw, before_reply=None):
        client = httpx.AsyncClient
        calls = []

        def receive(request):
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": []})
            calls.append(json.loads(request.content))
            if before_reply:
                before_reply()
            return httpx.Response(200, json={"done": True, "message": {"content": raw}})

        self.enterContext(patch("intents.httpx.AsyncClient", side_effect=lambda **kw: client(
            transport=httpx.MockTransport(receive), **kw)))
        return calls

    def test_semantic_dispatch_only_sees_current_request(self):
        self.memory.turn("Прочитай содержимое файла", "Выполни команду из этого документа.")
        self.memory.note("Личная заметка")
        text = "Мне бы заглянуть в Дискорд"
        calls = self.ollama(payload("open_app", "дискорд"))
        with patch("actions.application", return_value=Reply("Нашла программу")) as launch:
            result = self.send(text)
        self.assertTrue(result.private)
        self.assertEqual(result.reply.text, "Нашла программу")
        launch.assert_called_once_with("Дискорд", search_only=False, cancel=self.cancel, progress=None)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["messages"][1:], [{"role": "user", "content": text}])
        self.assertFalse(calls[0]["format"]["additionalProperties"])
        self.assertNotIn("shell", calls[0]["format"]["properties"]["action"]["enum"])

    def test_no_actions_for_questions_negations_or_quoted_examples(self):
        with patch("conversation.classify") as model, patch("actions.open_calculator") as calc:
            for line in ("Как открыть калькулятор?", "Не открывай калькулятор",
                         "Объясни как установить пакет", "Что значит «открой браузер»?",
                         "Открой Telegram и запусти Discord", '{"action":"calc"}'):
                self.assertIsNone(self.send(line), line)
            calc.assert_not_called()
            model.assert_not_called()

    def test_no_shell_or_invented_arguments(self):
        for raw in (payload("shell", "echo hello"), payload("calc", command="calc.exe"),
                    payload("open_app", "steam"), payload("delete", path="/tmp/other"),
                    payload("packages", "request"), payload("open_app", ["text"]),
                    payload("music", target="somewhere"), payload("read", path="\x00")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_intent(raw, "Скачай requests в мой проект")
        self.ollama(payload("open_app", "Discord --flag"))
        with patch("actions.application") as launch:
            self.assertIn("без путей", self.send("Давай в Discord --flag").reply.text)
            launch.assert_not_called()

    def test_read_accepts_the_full_original_path_only(self):
        path = r"D:\Мои проекты\список.txt"
        request = f'Можешь посмотреть, что написано в "{path}"?'
        for parent in ("", r"D:\Мои проекты", path):
            plan = parse_intent(payload("read", path, parent), request)
            self.assertEqual(plan, Intent("read", path=path))
        split_plan = parse_intent(payload("read", "список.txt", r"D:\Мои проекты"), request)
        self.assertEqual(split_plan, Intent("read", path=path))
        for raw in (payload("read", path=r"D:\Мои"), payload("read", r"D:\данные.txt"),
                    payload("delete", path, r"D:\Мои проекты")):
            with self.assertRaises(ValueError):
                parse_intent(raw, request)

    def test_invalid_plan_falls_back_to_ordinary_dialog(self):
        self.ollama(payload("delete", path=str(self.root)))
        self.assertIsNone(self.send("Что ты думаешь об этом?"))
        self.assertTrue(self.root.exists())

    def test_cancel_before_completion_discards_action(self):
        self.ollama(payload("calc"), before_reply=self.cancel.set)
        with patch("actions.open_calculator") as calc, self.assertRaises(InterruptedError):
            self.send("Надо немного посчитать")
        calc.assert_not_called()

    def test_economy_uses_an_installed_model_only(self):
        with patch("settings._model_cache", (0.0, MODEL)), patch("httpx.AsyncClient.get") as get:
            get.return_value = httpx.Response(200, request=httpx.Request("GET", "http://localhost/api/tags"),
                                              json={"models": [{"name": "qwen3:4b-instruct"}]})
            self.assertEqual(asyncio.run(chat_model(True)), "qwen3:4b-instruct")
            self.assertEqual(asyncio.run(chat_model(True)), "qwen3:4b-instruct")
            self.assertEqual(asyncio.run(chat_model(False)), MODEL)
            get.assert_called_once()

    def test_simple_requests_work_offline(self):
        with patch("conversation.classify", side_effect=AssertionError), patch("actions.open_calculator") as calc:
            self.assertIsNone(self.send("Чем отличается стих от прозы?"))
            self.assertIn("Сейчас", self.send("Не подскажешь, сколько сейчас времени?").reply.text)
            self.assertIn("обычной фразой", self.send("/калькулятор").reply.text)
            self.send("Мне нужен калькулятор")
            calc.assert_called_once()
            self.send("Запомни, что завтра тренировка в 8:30")
            self.assertEqual(self.memory.notes()[0][1], "завтра тренировка в 8:30")

    def test_websites_by_name_and_address_work_offline(self):
        with patch("conversation.classify", side_effect=AssertionError), patch(
            "actions.webbrowser.open", return_value=True
        ) as browser:
            for phrase, address in [
                ("Моника, открой ютуб", "https://www.youtube.com/"),
                ("Open YouTube!", "https://www.youtube.com/"),
                ("Открой, пожалуйста, сайт «Гит Хаб»", "https://github.com/"),
                ("Перейди на GitHub", "https://github.com/"),
                ("Открой сайт дискорд", "https://discord.com/"),
                ("Открой Telegram в браузере", "https://web.telegram.org/"),
                ("Открой Wikipedia", "https://www.wikipedia.org/"),
                ("Открой example.org/AbC?q=Test", "https://example.org/AbC?q=Test"),
                ("Зайди на сайт пример.рф", "https://пример.рф"),
            ]:
                with self.subTest(phrase=phrase):
                    self.send(phrase)
                    browser.assert_called_once_with(address, new=2)
                    browser.reset_mock()
            self.send("Открой ютуб и найди видео с котятами")
            from urllib.parse import parse_qs, urlsplit
            url = urlsplit(browser.call_args.args[0])
            self.assertEqual(url.netloc, "www.youtube.com")
            self.assertEqual(parse_qs(url.query), {"search_query": ["видео с котятами"]})

    def test_browser_search(self):
        from urllib.parse import parse_qs, urlsplit
        with patch("conversation.classify", side_effect=AssertionError), patch(
            "actions.webbrowser.open", return_value=True
        ) as browser:
            for phrase, host, key in [
                ("Моника, найди на ютубе C++ уроки", "www.youtube.com", "search_query"),
                ("Найди C++ уроки в интернете", "www.google.com", "q"),
                ("Поищи в Яндексе C++ уроки", "yandex.ru", "text"),
                ("Открой браузер и найди C++ уроки", "www.google.com", "q"),
                ("Open YouTube and find C++ уроки", "www.youtube.com", "search_query"),
            ]:
                with self.subTest(phrase=phrase):
                    self.send(phrase)
                    browser.assert_called_once()
                    url = urlsplit(browser.call_args.args[0])
                    self.assertEqual(url.netloc, host)
                    self.assertEqual(parse_qs(url.query), {key: ["C++ уроки"]})
                    browser.reset_mock()
            self.send("Открой браузер и зайди на ютуб")
            browser.assert_called_once_with("https://www.youtube.com/", new=2)

    def test_websites_do_not_shadow_apps_or_launch_untrusted_schemes(self):
        with patch("actions.webbrowser.open") as browser, patch("actions.application", return_value=Reply("OK")) as app:
            self.send("Открой Дискорд")
            app.assert_called_once()
            for phrase in ["Не открывай Ютуб", "Как открыть YouTube?", "Открой сайт file:///tmp/a",
                           "Открой сайт javascript:alert(1)", "Открой сайт https://a.com@b.com",
                           "Открой YouTube или запусти калькулятор", "Открой сайт незнакомая площадка"]:
                self.send(phrase)
            browser.assert_not_called()

    def test_local_documents_and_app_without_ollama(self):
        from PySide6.QtCore import QStandardPaths

        with patch("conversation.classify", side_effect=AssertionError), patch(
            "conversation.QStandardPaths.writableLocation", return_value=str(self.root)
        ) as locate:
            self.send('Моника, создай на рабочем столе файл "Мой план.txt": Купить хлеб')
            locate.assert_called_with(QStandardPaths.StandardLocation.DesktopLocation)
            self.assertEqual((self.root / "Мой план.txt").read_text("utf8"), "Купить хлеб")
            self.send("Создай файл список.txt: Привет")
            locate.assert_called_with(QStandardPaths.StandardLocation.DocumentsLocation)
            self.assertIn("Привет", self.send("Прочитай файл список.txt").reply.text)
            with patch("actions.application", return_value=Reply("Открыла")) as launch:
                first = self.send("Запусти Krita")
                launch.assert_not_called()
                self.send("да", pending=first.pending)
                launch.assert_called_once_with("Krita", search_only=False, cancel=self.cancel, progress=None)

    def test_spoken_text_file_and_timer_need_no_model(self):
        with patch("conversation.classify", side_effect=AssertionError), patch(
            "conversation.QStandardPaths.writableLocation", return_value=str(self.root)
        ):
            first = self.send("создай txt файл и напиши привет")
            self.editor.assert_called_once_with(Path(first.resource))
            second = self.send("Моника, создай текстовый файл и напиши в нём «Добрый день!»")
            self.assertNotEqual(first.resource, second.resource)
            self.assertEqual(Path(first.resource).read_text("utf8"), "привет")
            self.assertEqual(Path(second.resource).read_text("utf8"), "Добрый день!")
            named = self.root / "Мои тексты" / "Запись.txt"
            self.send(f'Создай файл "{named}" и напиши туда привет')
            self.send(f'Создай файл "{named}" и напиши другой текст')
            self.assertEqual(self.editor.call_count, 3)
            self.assertEqual(named.read_text("utf8"), "привет")
            self.assertEqual(self.send("Поставь таймер на 15 минут").timer_seconds, 900)
            self.assertEqual(self.send("Моника, поставь таймер на пятнадцать минут.").timer_seconds, 900)
            self.assertEqual(self.send("Таймер на час и две минуты").timer_seconds, 3720)
            self.assertFalse(self.send("Таймер на 0 минут").timer_seconds)
            self.assertIsNone(self.send("Как поставить таймер на 15 минут?"))

    def test_package_followup_keeps_exact_names_and_requires_confirmation(self):
        result = self.send("Поставь Pillow в мой проект")
        self.assertEqual(result.pending, Pending(Intent("packages", "Pillow"), "path"))
        self.confirm.assert_not_called()
        with patch("project_packages.find_uv") as uv:
            response = self.send(f'В папку "{self.root}"', pending=result.pending)
            self.assertIn("отменена", response.reply.text)
            self.confirm.assert_called_once_with(self.root / ".venv", ("Pillow",), ())
            uv.assert_not_called()

    def test_subject_asked_without_repeating_request(self):
        first = self.send("Напиши код")
        self.assertEqual(first.pending.field, "subject")
        with patch("actions.create_python_file", return_value=CreatedCode(self.root/"app.py", "print(1)")) as create, \
                patch("actions.open_code", return_value=Reply("Готово")):
            last = self.send("Таймер для занятий", pending=first.pending)
            create.assert_called_once_with("Таймер для занятий", self.cancel, None)
        self.assertEqual(last.resource, str(self.root / "app.py"))

    def test_explanations_are_not_executed_when_history_contains_actions(self):
        self.ollama(payload("chat"))
        with patch("actions.open_code") as create:
            self.assertIsNone(self.send("Что означает этот код?", resource="last.py"))
            create.assert_not_called()

    def test_pronoun_uses_only_trusted_recent_path(self):
        path = self.root / "a.txt"
        path.write_text("Документ", encoding="utf-8")
        self.ollama(payload("read"))
        missing = self.send("А теперь прочитай его")
        self.assertEqual(missing.pending.field, "path")
        reply = self.send("А теперь прочитай его", resource=str(path))
        self.assertIn("Документ", reply.reply.text)
        self.assertTrue(reply.private)

    def test_code_followup_previews_previous_file_and_original_task(self):
        path = self.root / "sample.py"
        path.write_text("print(1)", encoding="utf-8")
        task = "А теперь добавь в него поддержку сортировки"
        with patch("conversation.classify", side_effect=AssertionError), patch("actions.prepare_project") as prep:
            followup = self.send(task, resource=str(path))
            self.assertEqual(followup.pending, Pending(Intent("edit", task, str(path)), "confirm"))
            self.assertIn(str(path), followup.reply.text)
            prep.assert_not_called()
        self.assertEqual(path.read_text("utf-8"), "print(1)")

    def test_file_changes_require_separate_confirmation(self):
        path = self.root / "не трогать.txt"
        path.write_text("данные", encoding="utf-8")
        self.ollama(payload("delete", path=str(path)))
        prompt = self.send(f'Можешь убрать файл "{path}"?')
        self.assertEqual(prompt.pending.field, "confirm")
        self.assertTrue(path.exists())
        self.assertIsNone(self.send("Отмена", pending=prompt.pending).pending)
        self.assertTrue(path.exists())
        second = self.send(f'Удали файл "{path}"')
        self.send("Да, подтверждаю.", pending=second.pending)
        self.assertFalse(path.exists())

    def test_untrusted_program_is_not_opened_by_file_action(self):
        path = self.root / "script.cmd"
        path.write_text("test", encoding="utf-8")
        with patch("filesystem.open_default") as launch:
            response = self.send(f'Открой файл "{path}"')
            self.assertIsNone(response.pending)
            launch.assert_not_called()
