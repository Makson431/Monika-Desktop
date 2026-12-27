"""Resolve explicit website requests locally, without model-generated URLs."""
import re
from urllib.parse import urlencode, urlsplit

from natural_phrases import APP_NAMES, MULTIPLE, PREFIX, TAIL


SITES = {
    "www.youtube.com": "youtube|you tube|ютуб|ютюб|ютьюб|ю туб|ютубе|ютюбе|ютьюбе|ютуп",
    "music.youtube.com": "youtube music|ютуб музыка|ютуб мьюзик",
    "www.google.com": "google|гугл|гугл поиск",
    "mail.google.com": "gmail|джимейл|джи мейл|гугл почта",
    "drive.google.com": "google drive|гугл диск|гугл драйв",
    "docs.google.com": "google docs|гугл документы",
    "maps.google.com": "google maps|гугл карты",
    "translate.google.com": "google translate|гугл переводчик",
    "yandex.ru": "яндекс|yandex",
    "ya.ru": "я ру|ya ru",
    "music.yandex.ru": "яндекс музыка|yandex music|яндекс музыку",
    "disk.yandex.ru": "яндекс диск|yandex disk",
    "mail.yandex.ru": "яндекс почта|яндекс почту|yandex mail",
    "vk.com": "vk|вк|в контакте|вконтакте|vkontakte",
    "vkvideo.ru": "вк видео|vk video",
    "rutube.ru": "рутуб|рутюб|rutube",
    "github.com": "github|git hub|гитхаб|гит хаб|гитхабе",
    "gitlab.com": "gitlab|гитлаб|гит лаб",
    "stackoverflow.com": "stackoverflow|stack overflow|стек оверфлоу",
    "habr.com": "habr|хабр",
    "www.python.org": "python|питон|пайтон",
    "chatgpt.com": "chatgpt|chat gpt|чат гпт|чат джипити|чат джи пи ти",
    "www.wikipedia.org": "wikipedia|википедия|википедию|вики",
    "www.twitch.tv": "twitch|твич",
    "www.kinopoisk.ru": "кинопоиск|kinopoisk",
    "mail.ru": "мейл ру|майл ру|mail ru",
    "www.tiktok.com": "tiktok|tik tok|тикток|тик ток",
    "www.reddit.com": "reddit|реддит|редит",
    "www.pinterest.com": "pinterest|пинтерест",
    "www.instagram.com": "instagram|инстаграм",
    "discord.com": "discord|дискорд",
    "web.telegram.org": "telegram|телеграм|телеграмм|telegram web|телеграм веб",
    "web.whatsapp.com": "whatsapp|ватсап",
    "open.spotify.com": "spotify|спотифай",
    "store.steampowered.com": "steam|стим",
    "www.ozon.ru": "ozon|озон",
    "www.wildberries.ru": "wildberries|вайлдберриз|вб",
    "www.avito.ru": "avito|авито",
}


def _key(value):
    return re.sub(r"[\s-]+", "", value.casefold())


HOSTS = {_key(alias): host for host, names in SITES.items() for alias in names.split("|")}
REQUEST = re.compile(
    r"(?:(открой|открыть|откроешь|запусти|включи|open|visit)|"
    r"(зайди на|перейди на|зайди в|перейди по ссылке|go to))\s+"
    r"(?:(?:мне|пожалуйста|please)[, ]+)*"
    r"(?:(сайт|веб-сайт|страницу|в браузере|website|site)\s+)?(.+)", re.I,
)
DOMAIN = re.compile(r"(?:[a-zа-яё0-9](?:[a-zа-яё0-9-]{0,61}[a-zа-яё0-9])?\.)+"
                    r"(?:[a-zа-яё]{2,63}|xn--[a-z0-9-]+)", re.I)

SEARCH_ENGINES = {
    "www.youtube.com": ("YouTube", "https://www.youtube.com/results", "search_query"),
    "www.google.com": ("Google", "https://www.google.com/search", "q"),
    "yandex.ru": ("Яндексе", "https://yandex.ru/search/", "text"),
}
DESTINATION = (r"(?:на|в|через|on|in)\s+(?:ют(?:ью|ю|у)[бп]е?|you\s*tube|гугле?|google|"
               r"яндексе?|yandex|интернете|браузере|браузер|сети|browser)")
FIND = r"(?:найди|поищи|искать|найти|search(?: for)?|find)(?:\s+мне)?"


def _search(line):
    match = re.fullmatch(
        rf"(?:открой|запусти|open)\s+(.+?),?\s+(?:и|and)\s+{FIND}(?:\s+там)?\s+(.+)", line, re.I)
    if match:
        destination, query = match.groups()
        destination = re.sub(r"^(?:сайт|в браузере)\s+", "", destination, flags=re.I)
    elif match := re.fullmatch(rf"{FIND}\s+({DESTINATION})[ ,:]+(.+)", line, re.I):
        destination, query = match.groups()
    elif match := re.fullmatch(rf"{FIND}\s+(.+?)\s+({DESTINATION})", line, re.I):
        query, destination = match.groups()
    elif match := re.fullmatch(r"(загугли|погугли)\s+(.+)", line, re.I):
        destination, query = "google", match[2]
    else:
        return None
    destination = re.sub(r"^(?:на|в|через|on|in)\s+", "", destination, flags=re.I).casefold()
    if destination in {"браузер", "браузере", "интернете", "сети", "browser", "гугле"}:
        destination = "google"
    elif destination == "яндексе":
        destination = "yandex"
    engine = SEARCH_ENGINES.get(HOSTS.get(_key(destination)))
    query = query.strip(' «»"')
    if not engine or not query or MULTIPLE.search(query) or re.search(r"\band\s+(?:open|run|search|find)\b", query, re.I):
        return None
    title, base, key = engine
    return "поиск в " + title, base + "?" + urlencode({key: query})


def _address(value, explicit):
    if re.search(r'[\s\\\x00-\x1f\x7f"<>]', value):
        return None
    has_scheme = "://" in value
    url = value if has_scheme else "https://" + value
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in {"https", "http"} or not DOMAIN.fullmatch(parts.netloc):
        return None
    if not explicit and not has_scheme and parts.netloc.split(".")[-1].lower() in {
        "txt", "md", "py", "pyw", "exe", "bat", "cmd", "sh", "json", "pdf", "doc", "docx",
        "xls", "xlsx", "html", "css", "js", "zip", "png", "jpg", "csv", "lnk", "ini", "log",
    }:
        return None
    return parts.netloc, url


def website_request(line):
    """Return (display name, URL), an empty URL for clarification, or None for other intents."""
    for _ in range(3):
        line = PREFIX.sub("", line)
    line = re.sub(r"^(\w+),\s*", r"\1 ", line)
    line = TAIL.sub("", line.rstrip(" .!?"))
    if re.search(r"[\r\n\x00]", line):
        return None
    search = _search(line)
    if search:
        return search
    line = re.sub(r"^(?:открой|запусти) браузер,? и (?:зайди на|перейди на|открой) ",
                  "открой в браузере ", line, flags=re.I)
    match = REQUEST.fullmatch(line)
    if not match:
        return None
    verb, navigate, site, name = match.groups()
    suffix = re.search(r"\s+(?:в браузере|как сайт|in browser)$", name, re.I)
    if suffix:
        name = name[:suffix.start()]
    explicit = bool(site or navigate or suffix or (verb or "").lower() == "visit")
    if MULTIPLE.search(name) or re.match(r"^(?:приложение|программу|файл|папку)\b", name, re.I):
        return None
    name = name.strip(' «»"')
    if not explicit and name.casefold() in APP_NAMES and name.casefold() != "yandex":
        return None
    host = HOSTS.get(_key(name))
    if host:
        return host, "https://" + host + "/"
    address = _address(name, explicit)
    if address:
        return address
    if site or suffix or "://" in name or (navigate and navigate.casefold() != "зайди в"):
        return name, ""
    return None
