"""Hindi numbers as spoken words, so the voice reads them right and the captions match what is said.

The cloned Hindi voice garbles digits — "₹16.99 लाख" came out as "मनसर 80,00,00" — so before voicing every
number in a Hindi script becomes words: "₹16.99 लाख" → "सोलह लाख निन्यानवे हज़ार रुपये", "52 kWh" →
"बावन किलोवाट-आवर", "2026" → "दो हज़ार छब्बीस", "12%" → "बारह प्रतिशत". Indian grouping (लाख, करोड़).
"""

import re

ONES = [
    "शून्य",
    "एक",
    "दो",
    "तीन",
    "चार",
    "पाँच",
    "छह",
    "सात",
    "आठ",
    "नौ",
    "दस",
    "ग्यारह",
    "बारह",
    "तेरह",
    "चौदह",
    "पंद्रह",
    "सोलह",
    "सत्रह",
    "अठारह",
    "उन्नीस",
    "बीस",
    "इक्कीस",
    "बाईस",
    "तेईस",
    "चौबीस",
    "पच्चीस",
    "छब्बीस",
    "सत्ताईस",
    "अट्ठाईस",
    "उनतीस",
    "तीस",
    "इकतीस",
    "बत्तीस",
    "तैंतीस",
    "चौंतीस",
    "पैंतीस",
    "छत्तीस",
    "सैंतीस",
    "अड़तीस",
    "उनतालीस",
    "चालीस",
    "इकतालीस",
    "बयालीस",
    "तैंतालीस",
    "चवालीस",
    "पैंतालीस",
    "छियालीस",
    "सैंतालीस",
    "अड़तालीस",
    "उनचास",
    "पचास",
    "इक्यावन",
    "बावन",
    "तिरेपन",
    "चौवन",
    "पचपन",
    "छप्पन",
    "सत्तावन",
    "अट्ठावन",
    "उनसठ",
    "साठ",
    "इकसठ",
    "बासठ",
    "तिरेसठ",
    "चौंसठ",
    "पैंसठ",
    "छियासठ",
    "सड़सठ",
    "अड़सठ",
    "उनहत्तर",
    "सत्तर",
    "इकहत्तर",
    "बहत्तर",
    "तिहत्तर",
    "चौहत्तर",
    "पचहत्तर",
    "छिहत्तर",
    "सतहत्तर",
    "अठहत्तर",
    "उन्यासी",
    "अस्सी",
    "इक्यासी",
    "बयासी",
    "तिरासी",
    "चौरासी",
    "पचासी",
    "छियासी",
    "सत्तासी",
    "अट्ठासी",
    "नवासी",
    "नब्बे",
    "इक्यानवे",
    "बानवे",
    "तिरानवे",
    "चौरानवे",
    "पचानवे",
    "छियानवे",
    "सत्तानवे",
    "अट्ठानवे",
    "निन्यानवे",
]
assert len(ONES) == 100

DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
# both spellings of ड़ / ज़: one code point, or letter + nukta
SCALE = {"करो\u095c": 10_000_000, "करोड\u093c": 10_000_000, "crore": 10_000_000, "cr": 10_000_000,
         "लाख": 100_000, "lakh": 100_000, "lac": 100_000, "ह\u095bार": 1000, "हज\u093cार": 1000, "हजार": 1000, "thousand": 1000, "k": 1000}  # fmt: skip
UNITS = {
    "kwh": "किलोवाट-आवर", "kw": "किलोवाट", "km": "किलोमीटर", "kmph": "किलोमीटर प्रति घंटा",
    "km/h": "किलोमीटर प्रति घंटा", "kmpl": "किलोमीटर प्रति लीटर", "kg": "किलो", "gb": "जीबी", "tb": "टीबी",
    "mah": "एमएएच", "v": "वोल्ट", "w": "वॉट", "hp": "हॉर्सपावर", "cc": "सीसी", "mm": "मिलीमीटर",
    "%": "प्रतिशत", "x": "गुना", "mp": "मेगापिक्सल", "hz": "हर्ट्ज़",
}  # fmt: skip


def words(n: int) -> str:
    """0 … 999,99,99,999 in Hindi words (Indian grouping)."""
    if n < 100:
        return ONES[n]
    parts = []
    for size, name in ((10_000_000, "करोड़"), (100_000, "लाख"), (1000, "हज़ार"), (100, "सौ")):
        if n >= size:
            parts.append(f"{words(n // size)} {name}")
            n %= size
    if n:
        parts.append(ONES[n])
    return " ".join(parts)


def _decimal(int_part: str, frac: str) -> str:
    return f"{words(int(int_part))} दशमलव " + " ".join(ONES[int(d)] for d in frac)


_NUM = r"(?P<num>\d[\d,]*(?:\.\d+)?)"
_SCALE_WORDS = "|".join(sorted(map(re.escape, SCALE), key=len, reverse=True))
_UNIT_WORDS = "|".join(sorted(map(re.escape, UNITS), key=len, reverse=True))
PATTERN = re.compile(
    # not part of a word like "EV6" / "iPhone15"; the danda "।" ends a word, other Devanagari doesn't
    rf"(?P<rupee>₹|rs\.?\s*|inr\s*)?(?<![A-Za-z0-9.,\u0900-\u0963]){_NUM}\s*"
    rf"(?:(?P<scale>(?:{_SCALE_WORDS})(?:\s+(?:{_SCALE_WORDS}))?)(?![\w\u0900-\u0963\u0966-\u097F])"
    rf"|(?P<unit>{_UNIT_WORDS})(?![a-z]))?",
    re.IGNORECASE,
)


def _spoken(m: re.Match) -> str:
    raw = m.group("num").replace(",", "")
    scale, unit = m.group("scale"), m.group("unit")
    if scale and len(scale.split()) == 2:  # "1.2 लाख करोड़" → "एक लाख बीस हज़ार करोड़"
        inner, outer = scale.split()
        out = f"{words(round(float(raw) * SCALE[inner.lower()]))} {words(SCALE[outer.lower()]).split()[-1]}"
    elif scale:  # "16.99 लाख" → 16,99,000 → "सोलह लाख निन्यानवे हज़ार"
        value = round(float(raw) * SCALE[scale.lower()])
        out = words(value)
    elif "." in raw:
        out = _decimal(*raw.split(".", 1))
    else:
        out = words(int(raw)) if len(raw) <= 9 else " ".join(ONES[int(d)] for d in raw)
    if unit:
        out += " " + UNITS[unit.lower()]
    if m.group("rupee"):
        out += " रुपये"
    return out + (" " if m.group(0).endswith(" ") else "")


def spoken_hindi(text: str) -> str:
    """Every number in a Hindi sentence written out as it is spoken."""
    text = text.translate(DEVANAGARI_DIGITS)
    return " ".join(PATTERN.sub(_spoken, text).split())
