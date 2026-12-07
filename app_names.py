import re
from difflib import SequenceMatcher


ALIASES = {
    "хром": "chrome", "гугл хром": "google chrome", "опера": "opera",
    "эйдж": "microsoft edge", "фаерфокс": "firefox", "файрфокс": "firefox",
    "стим": "steam", "дискорд": "discord", "телеграм": "telegram",
    "телеграмм": "telegram", "спотифай": "spotify", "яндекс браузер": "yandex",
    "вс код": "visual studio code", "ви эс код": "visual studio code",
    "вижуал студио код": "visual studio code", "визуал студио код": "visual studio code",
    "обс": "obs", "эпик геймс": "epic games", "ватсап": "whatsapp",
    "зум": "zoom", "фотошоп": "photoshop", "майнкрафт": "minecraft",
    "пайчарм": "pycharm", "пай чарм": "pycharm", "ворд": "word", "эксель": "excel",
}
LATIN = str.maketrans(dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    "a b v g d e yo zh z i y k l m n o p r s t u f h ts ch sh sch _ y _ e yu ya".split())))


def normalized(name):
    return " ".join(re.findall(r"[^\W_]+", name.casefold()))


def phonetic(name):
    value = name.translate(LATIN).replace("_", "").replace(" ", "")
    for src, dst in (("ph", "f"), ("ck", "k"), ("c", "k"), ("q", "k"), ("w", "v"), ("x", "ks")):
        value = value.replace(src, dst)
    return value


def score(query, name):
    if query == name:
        return 1.0
    best = 0.0
    n = len(query.split())
    words = name.split()
    for start in range(len(words)):
        target = " ".join(words[start:start + n])
        a, b = phonetic(query), phonetic(target)
        if not a or not b:
            continue
        if a == b:
            best = max(best, 0.96)
        elif min(len(a), len(b)) >= 3:
            ratio = SequenceMatcher(None, a, b).ratio()
            skeleton = re.sub("[aeiouy]", "", a)
            if a[0] == b[0] and len(skeleton) >= 3 and skeleton == re.sub("[aeiouy]", "", b):
                ratio = max(ratio, 0.90)
            best = max(best, ratio * 0.97)
    return best


def query_variants(q):
    variants = {q}
    if q in ALIASES:
        variants.add(ALIASES[q])
    else:
        ratio, alias = max((SequenceMatcher(None, q, a).ratio(), a) for a in ALIASES)
        if len(q) >= 4 and ratio >= 0.83:
            variants.add(ALIASES[alias])

    return variants
