"""The channel network: each YouTube channel has its own niche, language, voice, volume and priority.

Channels live in the `channels` table (edit them in the portal › Channels or with `twin channel …`).
The first run seeds the two original channels from the old per-language settings, so nothing changes
for them: `main-en` (the English channel) and `aiguru-hi` (the Hindi channel, now Daily News World). Language traits that are the
same for every channel in a language (fonts, Whisper model, Kokoro language) stay in src/languages.py.
"""

from pathlib import Path

from sqlmodel import Session, col, select

from src import db
from src.config import Settings
from src.db import Channel
from src.languages import LANGS, Lang, lang

LEGACY = {
    "en": "main-en",
    "hi": "aiguru-hi",
}  # before channels, the language code was the channel (db.legacy_channel)


def _seed(s: Settings) -> list[Channel]:
    """The two original channels, with exactly the settings they ran with before."""
    hi = LANGS["hi"]
    return [
        Channel(
            slug="aiguru-hi", name="Daily News World", language="hi", priority_rank=1,
            enabled="hi" in s.languages, niche=s.niche, audience=hi.audience,
            shorts_per_day=s.hi_shorts_per_day, min_shorts_per_day=min(1, s.hi_shorts_per_day),
            long_per_week=s.hi_long_per_week, community_per_week=s.hi_community_per_week,
            trend_queries=list(hi.trend_queries), voice_mode="own" if s.own_voice_hi else "ai",
            ai_voice=s.hi_voice, voice_exaggeration=s.tts_exaggeration, voice_speed=s.voice_speed,
            presenter_name=s.presenter_name_hi or s.presenter_name, intro=s.intro_hi,
            token_file="youtube_token_hi.json",
        ),
        Channel(
            slug="main-en", name="daily story latest story daily stories", language="en", priority_rank=2,
            enabled="en" in s.languages, niche=s.niche, audience=s.audience,
            shorts_per_day=s.shorts_per_day, min_shorts_per_day=min(1, s.shorts_per_day),
            long_per_week=s.long_per_week, community_per_week=s.community_per_week,
            trend_queries=list(s.trend_queries), voice_mode="own" if s.own_voice_en else "ai",
            ai_voice=s.faceless_voice, voice_exaggeration=s.tts_exaggeration, voice_speed=s.voice_speed,
            presenter_name=s.presenter_name, intro=s.intro_en, token_file="youtube_token.json",
        ),
    ]  # fmt: skip


def ensure_seeded(s: Settings, ses: Session) -> None:
    if ses.exec(select(Channel.slug).limit(1)).first() is None:
        for ch in _seed(s):
            ses.add(ch)
        ses.flush()


def all_channels(s: Settings, enabled_only: bool = False) -> list[Channel]:
    """Channels in your priority order (rank 1 first)."""
    with db.session(s.db_path) as ses:
        ensure_seeded(s, ses)
        q = select(Channel).order_by(col(Channel.priority_rank), col(Channel.slug))
        if enabled_only:
            q = q.where(Channel.enabled, Channel.paused_reason == "")
        return list(ses.exec(q))


def active(s: Settings) -> list[Channel]:
    """Enabled, not paused channels — the ones the agents work for — in priority order."""
    return all_channels(s, enabled_only=True)


def stopped(s: Settings) -> set[str]:
    """Slugs of channels that are paused or switched off: nothing is made or published for them."""
    return {c.slug for c in all_channels(s) if c.paused_reason or not c.enabled}


def get(s: Settings, slug: str) -> Channel:
    with db.session(s.db_path) as ses:
        ensure_seeded(s, ses)
        ch = ses.get(Channel, slug) or ses.get(Channel, LEGACY.get(slug, ""))
    if ch is None:
        raise KeyError(f"no channel {slug!r}")
    return ch


def of_video(s: Settings, video: db.Video) -> Channel:
    return get(s, video.channel or LEGACY.get(video.language, "main-en"))


# --- per-channel answers (what used to be `if code == "hi"`) ------------------------------


def language(ch: Channel) -> Lang:
    return lang(ch.language)


def quotas(ch: Channel) -> dict[str, tuple[int, int]]:
    """format → (how many, per how many days)."""
    return {
        "short": (ch.shorts_per_day, 1),
        "long": (ch.long_per_week, 7),
        "community": (ch.community_per_week, 7),
    }


def writing_style(ch: Channel) -> str:
    return " ".join(x for x in (language(ch).writing_style, ch.writing_style_extra) if x)


def voice_ref(s: Settings, ch: Channel) -> Path | None:
    """Your voice reference for this channel when it's narrated in your voice (None = AI voice).
    A channel-specific clip (its own delivery) wins; else your main reference for the language."""
    if ch.voice_mode != "own":
        return None
    default = "voice_ref.wav" if ch.language == "en" else f"voice_ref_{ch.language}.wav"
    for ref in (Path(ch.voice_ref) if ch.voice_ref else None, s.twin_path / default):
        if ref and ref.is_file():
            return ref
    return None


def intro(ch: Channel) -> str:
    """'Hey everyone, I'm Sandeep.' for this channel ("" when no name or intro is set)."""
    name = ch.presenter_name.strip()
    if not (name and ch.intro):
        return ""
    return ch.intro.format(name=name, channel=ch.name)


def cta(ch: Channel) -> str:
    return ch.cta or language(ch).cta


def token_path(s: Settings, ch: Channel) -> Path:
    return s.secrets_path / (ch.token_file or f"youtube_token_{ch.slug}.json")


# --- editing (portal › Channels and `twin channel …` both come through here) --------------------

_TYPES = {name: f.annotation for name, f in Channel.model_fields.items()}
NOT_EDITABLE = {"slug", "created_at", "token_file", "logo_path", "banner_path"}  # images: upload endpoint
EDITABLE = set(Channel.model_fields) - NOT_EDITABLE  # the portal's Channels page and `twin channel set`
VISUAL_MODES = ("", "animation")  # "": stock footage + slides; "animation": 3D scenes for Shorts
LIST_FIELDS = {
    "trend_queries",
    "topic_include",
    "topic_exclude",
    "rss_feeds",
    "reel_keywords",
    "benchmark_channels",
}


def _coerce(field: str, value):
    kind = _TYPES[field]
    if kind is bool:
        return value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "on")
    if kind in (int, float):
        return kind(value)
    if field in LIST_FIELDS:
        return value if isinstance(value, list) else [q.strip() for q in str(value).split(",") if q.strip()]
    return str(value)


def update(s: Settings, slug: str, changes: dict) -> str:
    """Validate and apply changes to one channel. Changing the language only affects new videos:
    items already in production finish in the old language, unused ideas in the old language are
    set aside (skipped, not deleted), and it's refused when your voice has no sample in the new
    language yet."""
    unknown = set(changes) - (set(_TYPES) - NOT_EDITABLE)
    if unknown:
        raise ValueError(f"can't edit {', '.join(sorted(unknown))}")
    if "desk" in changes:
        from src.desks import DESKS

        if changes["desk"] and changes["desk"] not in DESKS:
            raise ValueError(f"unknown desk {changes['desk']!r} (one of: {', '.join(DESKS)})")
    if "visual_mode" in changes and changes["visual_mode"] not in VISUAL_MODES:
        raise ValueError(f"visual_mode must be one of: {', '.join(repr(m) for m in VISUAL_MODES)}")
    values = {k: _coerce(k, v) for k, v in changes.items()}
    with db.session(s.db_path) as ses:
        ensure_seeded(s, ses)
        ch = ses.get(Channel, slug)
        if ch is None:
            raise KeyError(f"no channel {slug!r}")
        notes = []
        new_lang = values.get("language")
        if new_lang and new_lang != ch.language:
            if new_lang not in LANGS:
                raise ValueError(f"language must be one of {', '.join(LANGS)}")
            trial = ch.model_copy(update={"language": new_lang, "voice_ref": ""})
            if values.get("voice_mode", ch.voice_mode) == "own" and voice_ref(s, trial) is None:
                raise ValueError(
                    f"record a sample of your voice in {LANGS[new_lang].name} first "
                    f"(data/twin/voice_ref_{new_lang}.wav), or switch the channel to an AI voice"
                )
            old = ses.exec(
                select(db.Topic).where(
                    db.Topic.channel == slug,
                    db.Topic.language == ch.language,
                    db.Topic.status == db.TopicStatus.idea,
                )
            ).all()
            for t in old:
                t.status = db.TopicStatus.skipped
                ses.add(t)
            notes.append(
                f"{len(old)} unused {ch.language} idea(s) set aside; new topics will be in {new_lang}"
            )
        if "voice_exaggeration" in values and not 0 <= values["voice_exaggeration"] <= 1:
            raise ValueError("voice_exaggeration must be between 0 and 1")
        if "content_type" in values and values["content_type"] not in ("explainer", "story"):
            raise ValueError("content_type must be explainer or story")
        if "publish_mode" in values and values["publish_mode"] not in ("manual", "veto_window", "auto"):
            raise ValueError("publish_mode must be manual, veto_window or auto")
        for k, v in values.items():
            setattr(ch, k, v)
        ses.add(ch)
        db.kv_set(ses, f"channel_log:{slug}:{db.utcnow().isoformat()}", repr(values)[:500])
    return (
        f"{ch.name}: "
        + ", ".join(f"{k} = {v}" for k, v in values.items())
        + "".join(f" · {n}" for n in notes)
    )


def reorder(s: Settings, slugs: list[str]) -> None:
    """Your priority order from the portal's drag-to-reorder list: first = rank 1."""
    with db.session(s.db_path) as ses:
        for rank, slug in enumerate(slugs, start=1):
            if ch := ses.get(Channel, slug):
                ch.priority_rank = rank
                ses.add(ch)


# --- logo & banner ---------------------------------------------------------------------------------

IMAGE_KINDS = {"logo": ("logo.png", (512, 512)), "banner": ("banner.jpg", (2560, 1440))}
MAX_UPLOAD_BYTES = 8 * 1024 * 1024


def save_image(s: Settings, slug: str, kind: str, data: bytes) -> Path:
    """Store an uploaded logo (square 512 px PNG, transparency kept) or banner (2560×1440 JPEG, YouTube's
    channel-art size, centre-cropped) for a channel. Raises ValueError for anything that isn't an image."""
    import io

    from PIL import Image, ImageOps, UnidentifiedImageError

    if kind not in IMAGE_KINDS:
        raise ValueError("kind must be logo or banner")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("image is larger than 8 MB")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError("that file is not an image (use PNG or JPG)") from e
    name, size = IMAGE_KINDS[kind]
    img = ImageOps.exif_transpose(img)
    if kind == "logo":
        img = ImageOps.fit(img.convert("RGBA"), size, Image.LANCZOS)
    else:
        img = ImageOps.fit(img.convert("RGB"), size, Image.LANCZOS, centering=(0.5, 0.5))
    folder = s.data_path / "channels" / slug
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    img.save(path, **({"optimize": True} if kind == "logo" else {"quality": 90}))
    with db.session(s.db_path) as ses:
        ch = ses.get(Channel, slug)
        if ch is None:
            raise KeyError(f"no channel {slug!r}")
        setattr(ch, f"{kind}_path", str(path))
        ses.add(ch)
    return path
