from enum import StrEnum


class Emotion(StrEnum):
    CALM = "calm"
    HAPPY = "happy"
    SAD = "sad"
    SUSPICIOUS = "suspicious"
    ANNOYED = "annoyed"
    REGRET = "regret"
    SARCASTIC = "sarcastic"
    BORED = "bored"
    CRYING = "crying"
    LAUGHING = "laughing"
    SURPRISED = "surprised"


FILES = {e: ("monika" if e == Emotion.CALM else e.value) + ".png" for e in Emotion}
NAMES = dict(
    zip(
        Emotion,
        (
            "Спокойствие",
            "Радость",
            "Печаль",
            "Подозрение",
            "Раздражение",
            "Раскаяние",
            "Сарказм",
            "Скука",
            "Слёзы",
            "Смех",
            "Удивление",
        ),
    )
)
