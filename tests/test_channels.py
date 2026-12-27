import json

import pysubs2

from src import channels, db
from src.agents.post_maker import brand_for
from src.render.compose import add_branding


def test_migration_moves_old_rows_onto_their_channel(settings):
    eng = db.engine_for(settings.db_path)
    with eng.begin() as conn:  # rows as they looked before channels existed
        conn.exec_driver_sql(
            "INSERT INTO topics (title, niche, angle, why_trending, format, language, channel, score, status, sources,"
            " fingerprint, created_at) VALUES ('Old en', 'n', '', '', 'short', 'en', '', 1, 'idea', '[]', 'old en',"
            " '2026-01-01'), ('Old hi', 'n', '', '', 'short', 'hi', '', 1, 'idea', '[]', 'hi:old hi', '2026-01-01')"
        )
        conn.exec_driver_sql(
            "INSERT INTO videos (format, language, channel, status, artifacts, created_at, updated_at) VALUES"
            " ('short', 'hi', '', 'published', '{}', '2026-01-01', '2026-01-01')"
        )
    db.migrate(eng)
    db.migrate(eng)  # running again changes nothing
    with db.session(settings.db_path) as ses:
        topics = {t.title: (t.channel, t.fingerprint) for t in ses.exec(db.select(db.Topic))}
        assert topics == {
            "Old en": ("main-en", "main-en:old en"),
            "Old hi": ("aiguru-hi", "aiguru-hi:old hi"),
        }
        assert ses.exec(db.select(db.Video)).one().channel == "aiguru-hi"
        # the same title can still be a topic on another channel, but not twice on one
        assert db.add_topic(ses, "Old hi", "n", language="hi", channel="aiguru-hi") is None
        assert db.add_topic(ses, "Old hi", "n", language="hi", channel="cyber-kavach") is not None


def test_seeded_channels_keep_the_old_settings(settings):
    settings.languages, settings.hi_shorts_per_day, settings.hi_voice = ["en", "hi"], 3, "hf_beta"
    settings.own_voice_hi, settings.intro_hi = True, "नमस्ते, मैं {name}"
    by_slug = {c.slug: c for c in channels.all_channels(settings)}
    hi = by_slug["aiguru-hi"]
    assert (hi.language, hi.shorts_per_day, hi.ai_voice, hi.voice_mode, hi.priority_rank) == (
        "hi",
        3,
        "hf_beta",
        "own",
        1,
    )
    assert hi.token_file == "youtube_token_hi.json" and by_slug["main-en"].token_file == "youtube_token.json"
    assert channels.quotas(hi)["short"] == (3, 1)


def test_channel_name_on_video_corner_and_intro_card(settings):
    hi = channels.get(settings, "aiguru-hi")
    channels.update(
        settings, "aiguru-hi", {"presenter_name": "संदीप", "intro": "नमस्ते दोस्तों, मेरा नाम {name} है।"}
    )
    hi = channels.get(settings, "aiguru-hi")
    script = {
        "segments": [{"narration": "Hook."}, {"narration": channels.intro(hi)}, {"narration": "Point."}]
    }
    brand = brand_for(hi, script)
    assert brand["name"] == "Daily News World" and brand["intro_index"] == 1
    timeline = {
        "duration": 20.0,
        "segments": [{"start": 0, "end": 2}, {"start": 2.2, "end": 4.0}, {"start": 4.2, "end": 20}],
    }
    subs = add_branding(pysubs2.SSAFile(), (1080, 1920), timeline, "Arial", brand)
    corner = next(e for e in subs if e.style == "Brand")
    card = next(e for e in subs if e.style == "NameCard")
    assert corner.start == 0 and corner.end >= 20000 and corner.text == "Daily News World"
    assert subs.styles["Brand"].alignment == pysubs2.Alignment.TOP_LEFT  # clear of the Shorts buttons
    assert card.start == 2200 and card.end <= 4400  # while the intro line is spoken
    channels.update(settings, "aiguru-hi", {"show_name_bug": False})
    assert brand_for(channels.get(settings, "aiguru-hi"), script) is None


def test_portal_channels_page_edits_order_and_language(settings):
    from fastapi.testclient import TestClient

    from src.portal.api import create_app

    client = TestClient(create_app(settings))
    data = client.get("/api/channels").json()
    assert [c["slug"] for c in data["channels"]] == ["aiguru-hi", "main-en"]
    assert {lang["code"] for lang in data["languages"]} >= {"hi", "en"}
    assert client.post("/api/channels/order", json={"slugs": ["main-en", "aiguru-hi"]}).status_code == 200
    assert [c["slug"] for c in client.get("/api/channels").json()["channels"]] == ["main-en", "aiguru-hi"]
    r = client.post("/api/channels/main-en", json={"shorts_per_day": 3, "accent_color": "#00AAFF"})
    assert r.status_code == 200 and channels.get(settings, "main-en").shorts_per_day == 3
    assert client.post("/api/channels/main-en", json={"slug": "x"}).status_code == 400
    assert client.post("/api/channels/main-en", json={"language": "fr"}).status_code == 400
    assert client.post("/api/channels/nope", json={"shorts_per_day": 1}).status_code == 404
    json.dumps(data)  # serialisable
