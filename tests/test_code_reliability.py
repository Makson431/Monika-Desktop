import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from brain import InvalidReply, ask, draft_text
from file_editor import Document, create_python_file, generate_file, validate_python


def file_answer(code, packages=()):
    return {"filename": "example.py", "content": code, "packages": list(packages)}


def chat_answer(text):
    return {"text": text, "pose": "stand", "animation": "IDLE", "emotion": "happy"}


def packet(answer, **extra):
    return {"done": True, "message": {"content": json.dumps(answer, ensure_ascii=False)}, **extra}


class GeneratedCode(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name) / "output"
        self.enterContext(patch("file_editor.code_folders", return_value=[self.output]))
        self.cancel = threading.Event()
        self.requests = []

    def ollama(self, *responses, before_reply=None):
        client = httpx.AsyncClient
        queue = iter(responses)

        def reply(request):
            self.requests.append(json.loads(request.content))
            if before_reply:
                before_reply()
            response = next(queue)
            return response if isinstance(response, httpx.Response) else httpx.Response(200, json=response)

        self.enterContext(patch("httpx.AsyncClient", side_effect=lambda **kwargs: client(
            transport=httpx.MockTransport(reply), **kwargs
        )))

    def payload(self, attempt):
        return json.loads(self.requests[attempt - 1]["messages"][-1]["content"])

    def test_new_file_repaired_without_importing_or_running_model_code(self):
        broken = "def sum2(a, b):\n    return a +\n"
        missing = "def sum2(a, b):\n    return a + bb\n"
        valid = "import requests\ndef sum2(a, b):\n    return a + b\nraise RuntimeError('Не запускать')\n"
        self.ollama(packet(file_answer(broken)), packet(file_answer(missing)),
                    packet(file_answer(valid, ["requests"])))
        with patch.dict("sys.modules", {"requests": None}):
            result = create_python_file("сложение", self.cancel)
        self.assertEqual(result.path.read_text("utf-8"), valid)
        self.assertEqual(result.packages, ("requests",))
        self.assertEqual(list(self.output.iterdir()), [result.path])
        self.assertIn("строка 2", self.payload(2)["repair"]["diagnostic"])
        self.assertEqual(self.payload(2)["repair"]["fragment"], broken)
        self.assertIn("bb", self.payload(3)["repair"]["diagnostic"])
        self.assertEqual(self.payload(3)["repair"]["fragment"], missing)
        self.assertEqual(self.payload(3)["request"], "сложение")

    def test_unrecoverable_python_never_reaches_disk(self):
        self.ollama(*[packet(file_answer("return 123\n"))] * 3)
        with self.assertRaisesRegex(InvalidReply, "3 попытки.*строка 1"):
            create_python_file("проверка", self.cancel)
        self.assertEqual(len(self.requests), 3)
        self.assertFalse(self.output.exists())

    def test_edit_resubmits_the_original_and_only_returns_corrected_text(self):
        path = self.output.parent / "script.PY"
        path.write_text("print(1)", encoding="utf-8")
        self.ollama(packet({"content": "print(two)"}), packet({"content": "print(2)"}))
        result = generate_file(Document.load(path), "выведи 2", self.cancel)
        self.assertEqual(result, "print(2)")
        self.assertEqual(self.payload(2)["original"], "print(1)")
        self.assertIn("two", self.payload(2)["repair"]["diagnostic"])
        self.assertEqual(path.read_text("utf-8"), "print(1)")

    def test_truncated_json_and_invalid_package_are_repaired(self):
        self.ollama(packet(file_answer("print(1)"), done_reason="length"),
                    packet(file_answer("print(2)", ["--help"])), packet(file_answer("print(3)")))
        result = create_python_file("три", self.cancel)
        self.assertEqual(result.content, "print(3)")
        self.assertIn("не закончила", self.payload(2)["repair"]["diagnostic"])
        self.assertIn("packages", self.payload(3)["repair"]["diagnostic"])

    def test_placeholder_only_file_is_not_passed_to_the_ide(self):
        self.ollama(packet(file_answer("# TODO\n")), packet(file_answer("def greet():\n    ...\n")),
                    packet(file_answer("def greet():\n    return 'Привет'\n")))
        result = create_python_file("функция приветствия", self.cancel)
        self.assertEqual(result.content, "def greet():\n    return 'Привет'\n")
        self.assertIn("нет реализации", self.payload(3)["repair"]["diagnostic"])

    def test_cancellation_stops_retries_before_writes(self):
        self.ollama(packet({"wrong": 42}), before_reply=self.cancel.set)
        with self.assertRaises(InterruptedError):
            create_python_file("тест", self.cancel)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.output.exists())

    def test_missing_model_does_not_retry(self):
        self.ollama(httpx.Response(404))
        with self.assertRaisesRegex(InvalidReply, "ollama pull"):
            create_python_file("тест", self.cancel)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.output.exists())

    def test_streaming_fragment_uses_only_decodable_text(self):
        prefix = '{"animation":"IDLE","emotion":"calm","pose":"stand","text":"'
        self.assertEqual(draft_text(prefix + 'Привет, \\"мир\\"'), 'Привет, "мир"')
        self.assertEqual(draft_text(prefix + 'ок\\u041'), '')
        self.assertEqual(draft_text(prefix + '\\ud800'), '')
        self.assertEqual(draft_text('{"text":"Готово","pose":'), 'Готово')
        self.assertEqual(draft_text(prefix + 'Ответ: ~~~python'), 'Ответ:')

    def test_chat_checks_each_python_block_and_retries_bad_json(self):
        question = "Покажи два примера"
        context = [{"role": "user", "content": "Пишу на Python"}]
        first = "```python\nprint(1)\n```\n"
        broken = first + "```Py\r\nprint(unknown_name)\r\n```"
        valid = first + "~~~python3\nprint(2)\n~~~"
        self.ollama({"done": True, "message": {"content": "{"}},
                    packet(chat_answer(broken)), packet(chat_answer(valid)))
        result = ask(question, context, lambda: None, self.cancel)
        self.assertEqual(result.text, valid)
        self.assertIn("unknown_name", self.requests[2]["messages"][-1]["content"])
        self.assertIn(question, self.requests[2]["messages"][-1]["content"])
        self.assertEqual(self.requests[2]["messages"][1], context[0])
        self.assertEqual(len(context), 1)

    def test_chat_rejects_unfinished_and_truncated_answers(self):
        self.ollama(packet(chat_answer("```python\nprint(1)")),
                    packet(chat_answer("обрезано"), done_reason="length"),
                    packet(chat_answer("```python\nprint(2)\n```")))
        result = ask("покажи пример", [], lambda: None, self.cancel)
        self.assertEqual(result.text, "```python\nprint(2)\n```")

    def test_chat_repairs_corrupt_stream_and_unencodable_text_before_speech(self):
        self.ollama(httpx.Response(200, content=b"{not-json}\n"),
                    {"done": True, "message": {"content": json.dumps(chat_answer("\ud800"))}},
                    packet(chat_answer("Хорошо!")))
        self.assertEqual(ask("тест", [], lambda: None, self.cancel).text, "Хорошо!")
        self.assertEqual(len(self.requests), 3)

    def test_explanations_and_other_languages_are_kept(self):
        text = "Ошибка\n```text\nreturn 1\n```\n```js\nconst x = 123;\n```"
        self.ollama(packet(chat_answer(text)))
        self.assertEqual(ask("Разбери код", [], lambda: None, self.cancel).text, text)

    def test_names_are_checked_only_on_generated_code(self):
        validate_python("print(value_from_host)", "embedded.py")
        with self.assertRaisesRegex(InvalidReply, "value_from_host"):
            validate_python("print(value_from_host)", "generated.py", check_names=True)
        with self.assertRaisesRegex(InvalidReply, "counter"):
            validate_python("counter = 1\ndef update():\n    counter += 1", "generated.py", check_names=True)
