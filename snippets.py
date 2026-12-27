"""Разметка кода для копирования и синтеза. Исходный ответ не меняется."""
import re

BLOCK = re.compile(
    r"^[ \t]*(?P<fence>\x60{3,}|~{3,})[^\r\n]*\r?\n(?P<code>.*?)"
    r"(?:^[ \t]*(?P=fence)[ \t]*\r?$|\Z)", re.M | re.S,
)


def blocks(text):
    return [match["code"] for match in BLOCK.finditer(text) if match["code"].strip()]


def for_voice(text):
    return BLOCK.sub("Код оставила в сообщении.", text)
