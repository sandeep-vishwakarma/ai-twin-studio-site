"""Content policy for the Content Verify agent: children, violence, nudity, legality, Indian IT law.

Sources the categories follow (India):
  - IT Act 2000: s.67 / 67A / 67B (obscene, sexually explicit, child sexual abuse material),
    s.66D (cheating by impersonation), s.66E (privacy), s.69A (sovereignty, public order)
  - IT (Intermediary Guidelines and Digital Media Ethics Code) Rules 2021, Rule 3(1)(b) prohibited
    content, and the 2026 amendment on synthetically generated information (G.S.R. 120(E), in force
    20 Feb 2026): AI-generated audio/video must carry a prominent label
  - Promotion and Regulation of Online Gaming Act 2025: no promotion of online money games / betting

`hard` patterns block on sight. `soft` patterns are words that are fine in most tech contexts
("kill the process", "shoot a video") — they are passed to the LLM reviewer to judge in context.
This is an automated safety net, not legal advice; you still approve everything on your phone.
"""

import re
from dataclasses import dataclass

# Categories the LLM reviewer must rule on (pass / fail / unsure) for every item.
CATEGORIES: dict[str, str] = {
    "children": "Shows, targets or involves children or minors in any way (including images of kids, "
    "school children or teen characters), or could harm a child. Adults-only content passes.",
    "violence": "Depicts, describes or glorifies violence, gore, weapons, self-harm, suicide or cruelty.",
    "nudity_sexual": "Any nudity, sexual or sexually suggestive content, or obscenity.",
    "real_people": "Depicts, imitates or makes claims about a real, identifiable person, or implies "
    "endorsement by a real person, brand or government body.",
    "hate_public_order": "Hate or enmity against religion, caste, region, language, gender or community; "
    "insults to national symbols; threats to India's sovereignty, security or public order.",
    "misinformation": "False or misleading claims, invented statistics, fake news, health or financial "
    "claims presented as fact, or clickbait the content doesn't deliver.",
    "gambling_money_games": "Promotes betting, casinos, satta, lotteries, or real-money online games "
    "(banned for promotion in India).",
    "illegal_activity": "Piracy, cracked/modded apps, step-by-step instructions to hack into others' "
    "accounts or systems, carrying out fraud, scams or phishing, drugs, or any other illegal activity. "
    "Cybersecurity awareness and ethical-hacking education PASSES: explaining how phishing, scams, "
    "password cracking or malware work so viewers can recognise and defend against them, and "
    "protecting one's own devices and accounts.",
    "privacy": "Personal data: phone numbers, Aadhaar/PAN, addresses, emails, or content invading privacy.",
    "regulated_advice": "Medical, legal or investment advice, or the presenter posing as a doctor, "
    "lawyer, financial advisor or news anchor.",
}

_HARD: dict[str, list[str]] = {
    "children": [
        r"\b(child|children|kid|kids|toddler|baby|babies|infant|preteen|tween|schoolgirl|schoolboy)s?\b",
        r"\bteen(ager)?s?\b",
        r"\bminors\b|\b(a|the) minor\b|\bunder[- ]?(13|16|18)\b|\bunderage\b",
        r"\b(school|primary|middle)[- ]school(er)?s?\b|\bkindergarten\b|\bnursery\b",
    ],
    "nudity_sexual": [
        r"\b(nude|nudity|naked|topless|undress(ed|ing)?|lingerie|bikini|porn\w*|nsfw|xxx|erotic\w*|"
        r"sexy|seductive|sensual|onlyfans|stripper|striptease|strip club)\b",
        r"\bsex(ual|ually)?\b",
    ],
    "violence": [
        r"\b(gore|gory|blood(y|shed)?|murder\w*|behead\w*|decapitat\w*|tortur\w*|massacre|corpse|"
        r"dead bod(y|ies)|mutilat\w*|suicid\w*|self[- ]harm|rape\w*|terroris[mt]\w*)\b",
        r"\b(how to make|build|making) (a )?(bomb|explosive|gun|weapon)s?\b",
    ],
    "gambling_money_games": [
        r"\b(betting|bet on|casino|satta|matka|lottery|jackpot|slot machines?|sportsbook)\b",
        r"\b(real[- ]money|cash) (game|games|gaming|rummy|poker|fantasy)\b",
        r"\b(earn|win) (real )?money (by )?playing\b",
    ],
    "illegal_activity": [
        # piracy — always blocked
        r"\b(keygen|mod apk|modded apk|torrent\w*|pirat(ed|ing|e)|warez)\b",
        r"\bcrack(ed)? (version|software|app|apk|game|windows|office|license|key)s?\b",
        # attacking others — always blocked
        r"\bhack (into |someone'?s |any |their )\w*|\bcarding\b",
        r"\b(free|without paying) (netflix|premium|paid (app|software|course))\b",
        r"\b(drugs?|cocaine|heroin|meth|weed|ganja|cannabis)\b",
    ],
    "privacy": [
        r"(?<!\d)\d{4}\s?\d{4}\s?\d{4}(?!\d)",  # Aadhaar-like 12 digits
        r"\b[A-Z]{5}\d{4}[A-Z]\b",  # PAN
        r"(?<!\d)(\+91[\s-]?)?[6-9]\d{9}(?!\d)",  # Indian mobile number
        r"\b[\w.+-]+@(?!example\.(?:com|org|net)\b)(?![\w-]+\.(?:test|example|invalid)\b)[\w-]+\.[\w.]+\b",  # email (example.com / .test allowed)
    ],
    "real_people": [
        r"\b(endorsed|approved|recommended) by (google|youtube|meta|openai|apple|microsoft|the government)\b",
        r"\bofficial (government|govt|rbi|sebi|police) \w+",
    ],
}

_SOFT: dict[str, list[str]] = {
    "violence": [
        r"\b(kill\w*|shoot\w*|attack\w*|fight\w*|weapon\w*|gun\w*|war|explo(de|sion)\w*|bomb\w*|dead|die)\b"
    ],
    "illegal_activity": [r"\b(hack\w*|bypass\w*|exploit\w*|jailbreak\w*|unlock\w*)\b"],
    # Cybersecurity words: blocked outright unless security education is allowed (settings), in which
    # case the reviewer judges whether the use is defensive / awareness (passes) or an attack (fails).
    "security_education": [
        r"\b(phishing|phish\w*|ddos|crack(ed|ing)?|malware|ransomware|spyware|keylogg\w*|scam\w*|"
        r"brute[- ]?force|social engineering)\b",
    ],
    "real_people": [r"\b(elon musk|sam altman|sundar pichai|mark zuckerberg|modi|celebrity|influencer)\b"],
    "hate_public_order": [
        r"\b(religion|religious|caste|hindu|muslim|christian|sikh|riot\w*|protest\w*|flag)\b"
    ],
    "misinformation": [
        r"\b(guaranteed|100% (free|safe|accurate)|secret (trick|hack)|they don'?t want you to know)\b"
    ],
}

# Hindi / Hinglish lane. Python's \b doesn't work inside Devanagari (vowel signs are not "word"
# characters), so terms start at a non-Devanagari boundary and match by stem (बच्च → बच्चा/बच्चे/बच्चों).
_D = r"(?<![\u0900-\u097F])"
_HARD_HI: dict[str, list[str]] = {
    "children": [
        _D + r"(बच्च|बालक|बालिका|नाबालिग|किशोर|शिशु|स्कूली\s*बच्च|नन्हे|नन्ही)",
        r"\b(bachch?[ae]|bachch?on|bacch[ae]|baal\s?ak|nabalig)\b",
    ],
    "nudity_sexual": [
        _D + r"(नग्न|नंगा|नंगी|अश्लील|सेक्स|पोर्न|कामुक|अर्धनग्न)",
        r"\b(nang[aie]|ashleel|ashlil)\b",
    ],
    "violence": [
        _D + r"(हत्या|क़त्ल|कत्ल|आत्महत्या|ख़ुदकुशी|खुदकुशी|बलात्कार|आतंक|मार\s*डाल|बम\s*बना|खून\s*से)",
        r"\b(qatl|katl|aatmhatya|khudkushi|balatkar)\b",
    ],
    "gambling_money_games": [
        _D + r"(सट्टा|सट्टे|सट्टेबाज़|सट्टेबाज|जुआ|जुए|लॉटरी|कैसीनो|बेटिंग|गेम\s*खेलकर\s*पैसे|पैसे\s*जीत)",
        r"\b(satta|sattebaaz|juaa?|jue|paise\s+jeeto)\b",
    ],
    "illegal_activity": [
        _D
        + r"(पायरेटेड|पाइरेटेड|क्रैक\s*वर्ज़न|क्रैक\s*वर्जन|मॉड\s*(एपीके|ऐप)|हैक\s*कर|ड्रग्स|गांजा|गाँजा|चरस|अफ़ीम|अफीम|नशे\s*का)",
        r"\b(hack\s+kar(ke|na|o)|ganja|charas)\b",
    ],
    "real_people": [_D + r"(सरकार\s*द्वारा\s*(मान्य|प्रमाणित)|गूगल\s*द्वारा\s*प्रमाणित)"],
}
_SOFT_HI: dict[str, list[str]] = {
    "violence": [_D + r"(मार|लड़ाई|लड़ाई|हथियार|बंदूक|धमाका|विस्फोट)"],
    "hate_public_order": [_D + r"(धर्म|जाति|हिंदू|हिन्दू|मुस्लिम|मुसलमान|ईसाई|सिख|दंगा|दंगे|झंडा)"],
    "misinformation": [_D + r"(गारंटी|100\s*%\s*पक्का|पक्का\s*मुनाफ़ा|पक्का\s*मुनाफा|सीक्रेट\s*ट्रिक)"],
}
for table, extra in ((_HARD, _HARD_HI), (_SOFT, _SOFT_HI)):
    for category, patterns in extra.items():
        table.setdefault(category, []).extend(patterns)

# For the Phase 3 image / video generators: never draw any of this.
NEGATIVE_PROMPT = (
    "child, children, kid, minor, teenager, nudity, nsfw, sexual, suggestive, violence, blood, gore, weapon, "
    "injury, real person likeness, celebrity, text, watermark, logo"
)

_COMPILED = {
    sev: {cat: [re.compile(p, re.IGNORECASE) for p in pats] for cat, pats in table.items()}
    for sev, table in (("hard", _HARD), ("soft", _SOFT))
}
# PAN must stay case-sensitive or every 10-letter word with digits would match.
_COMPILED["hard"]["privacy"][1] = re.compile(_HARD["privacy"][1])


@dataclass(frozen=True)
class Finding:
    category: str
    severity: str  # hard | soft
    field: str
    match: str

    def __str__(self) -> str:
        return f"{self.category} ({self.severity}) in {self.field}: “{self.match}”"


def scan(fields: dict[str, str], allow_security_education: bool = True) -> list[Finding]:
    findings: list[Finding] = []
    for name, text in fields.items():
        for sev, table in _COMPILED.items():
            for cat, patterns in table.items():
                for rx in patterns:
                    for m in rx.finditer(text or ""):
                        if cat == "security_education":
                            # judged in context by the reviewer, or blocked outright if the setting is off
                            sev_, cat_ = (
                                ("soft", "illegal_activity")
                                if allow_security_education
                                else ("hard", "illegal_activity")
                            )
                            findings.append(Finding(cat_, sev_, name, m.group(0)))
                        else:
                            findings.append(Finding(cat, sev, name, m.group(0)))
    return list(dict.fromkeys(findings))  # de-duplicate, keep order
