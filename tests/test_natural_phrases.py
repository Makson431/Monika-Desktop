import unittest

from intents import Intent
from natural_phrases import parse_phrase


class EverydayRequests(unittest.TestCase):
    def test_time_date_and_polite_intros(self):
        for phrase, expected in [
            ("не подскажешь, сколько сейчас времени?", "time"),
            ("Можешь мне подсказать, который час?", "time"),
            ("Моника, который сейчас час?", "time"),
            ("Моника, скажи мне, какое сегодня число?", "date"),
            ("Подскажешь, какая дата сегодня?", "date"),
            ("Я сегодня уже сбился со счёта, какое нынче число?", "date"),
            ("СКОЛЬКО ВРЕМЕНИ СЕЙЧАС?", "time"),
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_phrase(phrase), Intent(expected))

    def test_local_applications_and_music(self):
        for phrase, expected in [
            ("мне нужен калькулятор", Intent("calc")),
            ("Monika, не могла бы ты открыть браузер?", Intent("browser")),
            ("открой мне, пожалуйста, дискорд", Intent("open_app", "дискорд")),
            ("Моника! Можешь запустить Visual Studio Code?", Intent("open_app", "Visual Studio Code")),
            ("открой мне Блокнот, пожалуйста!", Intent("notepad")),
            ("Поищи приложение Телеграм", Intent("find_app", "Телеграм")),
            ("Можешь открыть домашнюю папку?", Intent("explorer")),
            ("я бы послушал музыку", Intent("music")),
            ("Я бы послушала музыку, Моника.", Intent("music")),
            ("поставь мне немного музыки", Intent("music")),
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_phrase(phrase), expected)

    def test_keep_payload_spelling_and_punctuation(self):
        for phrase, expected in [
            ("Запиши в заметки: в 15:00  забрать USB!", Intent("note", "в 15:00  забрать USB!")),
            ("запомни, что Мы встречаемся в субботу.", Intent("note", "Мы встречаемся в субботу.")),
            ("Запомни мне нужно забрать письмо", Intent("note", "мне нужно забрать письмо")),
            ("сделай мне на питоне таймер", Intent("code", "таймер")),
            ("Можешь создать скрипт на Python для RGB?", Intent("code", "для RGB?")),
            ("поставь Pillow в мой проект", Intent("packages", "Pillow")),
            ("поставь все зависимости для проекта", Intent("packages")),
            ('Установи библиотеки Pillow и PyYAML в проект "D:\\Мои  Дела"',
             Intent("packages", "Pillow PyYAML", path="D:\\Мои  Дела")),
            ("Скачай пакет opencv-python для ~/Projects/Example", Intent("packages", "opencv-python",
                                                                           path="~/Projects/Example")),
            ("Поставь зависимости в «D:\\Test App»", Intent("packages", path="D:\\Test App")),
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_phrase(phrase), expected)

    def test_uncertain_negative_quoted_and_compound_requests_are_not_executed(self):
        for phrase in (
            "Я пользуюсь браузером", "Что умеет калькулятор?", "Как открыть браузер?",
            "Объясни, сколько времени займёт установка", "У меня не открывается Discord",
            "Не открывай Калькулятор!", "Не запускай Discord", "Ты не могла бы не открывать Telegram?",
            "Что значит «включи музыку»?", "«Открой браузер»", "Поставь Chrome",
            "Открой Telegram и запусти Discord", "Сделай скрипт для теста и запусти его",
            "Установи пакет --help", "Открой файл test.py", "Открой D:\\run.exe",
            "Включи музыку\nи открой Блокнот", "Открой Discord --foo", "Открой powershell",
            "Мне нужна новая музыка", "Установи пакет https://example.org/x.whl", "мне нужна помощь",
            "Мне нужен код из сообщения", "Мне нужна программа для вызовов",
        ):
            with self.subTest(phrase=phrase):
                self.assertIsNone(parse_phrase(phrase))
