import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image

from src import thumbnails
from src.planner.schema import ThumbBrief
from src.render import thumbs
from src.render.thumbs import faces
from src.thumbbrief import check_brief, fallback_brief

SCRIPT = "अगर आपका पुराना मोबाइल नंबर आधार से जुड़ा है तो चौबीस घंटे में अपडेट कीजिए, फीस 50 रुपये है।"
TITLE = "Update Aadhaar Mobile Number: Step-by-Step Guide"


def brief(**kw) -> ThumbBrief:
    return ThumbBrief(**{"hook": "पुराना नंबर? खतरा!", "visual": "aadhaar card phone", **kw})


# --- brief checks ---------------------------------------------------------------------------------------


def test_good_hindi_brief_passes():
    assert check_brief(brief(kicker="आधार अपडेट", number="50"), "hi", TITLE, SCRIPT) == []


def test_hindi_channel_needs_devanagari_hook():
    assert any("Devanagari" in p for p in check_brief(brief(hook="Old Number Danger"), "hi", TITLE, SCRIPT))


def test_hook_may_not_repeat_the_title():
    assert any(
        "repeats the title" in p for p in check_brief(brief(hook="Update Aadhaar Mobile"), "en", TITLE, "")
    )


def test_unsaid_number_is_refused_but_a_number_said_in_words_is_fine():
    assert any("not said" in p for p in check_brief(brief(hook="99 घंटे में अपडेट"), "hi", TITLE, SCRIPT))
    assert check_brief(brief(hook="24 घंटे में अपडेट"), "hi", TITLE, SCRIPT) == []  # "चौबीस" is in the script
    assert check_brief(brief(hook="सिर्फ ₹500 से SIP"), "hi", TITLE, "सिर्फ पाँच सौ रुपये महीने") == []


def test_fallback_brief_uses_the_title_before_the_colon():
    assert fallback_brief(TITLE).hook == "Update Aadhaar Mobile"


# --- colours, face crop, faces sheet --------------------------------------------------------------------


def test_dark_brand_colour_is_made_readable_and_keeps_its_hue():
    out = thumbs.bright("#5a3a2a")  # Yojana Mitra brown
    assert thumbs._luma(out) > thumbs._luma("#5a3a2a")
    r, g, b = (int(out[i : i + 2], 16) for i in (1, 3, 5))
    assert r > g > b  # still an orange/brown, not grey


def _person(w=600, h=800) -> Image.Image:
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for y in range(100, 330):  # head: 200 px wide
        for x in range(200, 400):
            im.putpixel((x, y), (200, 150, 120, 255))
    for y in range(330, h):  # shoulders: full width
        for x in range(0, w):
            im.putpixel((x, y), (30, 30, 120, 255))
    return im


def test_head_crop_is_square_and_framed_on_the_head(tmp_path):
    src = tmp_path / "p.png"
    _person().save(src)
    with Image.open(thumbs.head_crop(src, tmp_path / "c.png")) as c:
        assert c.width == c.height
        assert c.width == round(200 * thumbs.HEAD_SPAN)  # from the head's width, not the shoulders'


def _sheet(path: Path) -> None:
    sheet = Image.new("RGB", (3 * 300 + 40, 3 * 380 + 40), "white")
    for r in range(3):
        for c in range(3):
            sheet.paste(
                Image.new("RGB", (290, 370), (40 + 20 * (3 * r + c), 60, 90)), (10 + c * 310, 10 + r * 390)
            )
    sheet.save(path)


def test_sheet_is_split_into_nine_photos_in_reading_order(tmp_path):
    _sheet(tmp_path / "s.png")
    photos = faces.split_sheet(tmp_path / "s.png")
    assert len(photos) == 9
    assert all(p.size == (290, 370) for p in photos)
    assert photos[1].getpixel((5, 5))[0] == 60  # second photo of the first row


def test_pick_prefers_the_mood_then_the_nearest_and_rotates(tmp_path):
    (tmp_path / "faces.json").write_text(
        json.dumps({"cyber_kavach": {"shocked": ["a.png", "b.png"], "serious": ["c.png"]}})
    )
    assert faces.pick(tmp_path, "cyber_kavach", "shocked", 1).name == "b.png"
    assert faces.pick(tmp_path, "cyber_kavach", "shocked", 2).name == "a.png"
    assert faces.pick(tmp_path, "cyber_kavach", "worried", 0).name == "c.png"  # no worried photo
    assert faces.pick(tmp_path, "unknown", "smile", 0) is None


def test_every_sheet_has_nine_tags_from_known_poses():
    for name, tags in faces.TAGS.items():
        assert len(tags) == 9, name
        assert set(tags) <= {*faces.POSES, "secret"}, name
    assert set(faces.TAGS) == set(faces.SHEET_CHANNELS)


# --- page and background --------------------------------------------------------------------------------


def test_page_has_face_circle_with_channel_name_and_escapes_text(tmp_path):
    face = tmp_path / "f.png"
    _person().save(face)
    page = thumbs.html(thumbs.ThumbSpec(hook="<b>x</b> खतरा", face=face, channel_name="Cyber Kavach"))
    assert 'class="disc"' in page and "textPath" in page and "Cyber Kavach" in page
    assert "&lt;b&gt;x&lt;/b&gt;" in page
    assert "CX" not in page.split("<style>")[1].split("</style>")[0]  # every placeholder filled


def test_background_is_the_clip_that_shows_the_topic_and_never_a_spooky_one(tmp_path, monkeypatch):
    credits = [
        {"source": "pixabay", "id": 1, "query": "abandoned forest hut", "description": "creepy, forest"},
        {
            "source": "pixabay",
            "id": 2,
            "query": "smartphone otp message",
            "description": "smartphone, otp, phone, hand, screen",
        },
    ]
    for i in (1, 2):
        (tmp_path / f"pixabay_{i}_720p.mp4").write_bytes(b"x")
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd[cmd.index("-i") + 1])
        Path(cmd[-1]).write_bytes(b"jpg")
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(thumbs.subprocess, "run", fake_run)
    assert thumbs.pick_background(credits, "smartphone otp", tmp_path, tmp_path / "bg.jpg")
    assert seen[0].endswith("pixabay_2_720p.mp4")
    assert thumbs.pick_background(credits[:1], "forest hut", tmp_path, tmp_path / "bg2.jpg") is None
    olives = [{"source": "pixabay", "id": 1, "query": "hand putting coins in glass jar savings",
               "description": "olive, green olive, jar, brine"}]  # fmt: skip
    assert thumbs.pick_background(olives, "coins savings money", tmp_path, tmp_path / "bg3.jpg") is None


# --- channel blocked for thumbnails (403) ----------------------------------------------------------------


def test_unverified_channel_is_noted_once_and_retried_after_a_day(settings):
    now = datetime(2027, 1, 1, 10, tzinfo=UTC)
    assert thumbnails.mark_thumbnail(settings, "cyber_kavach", ok=False, now=now) is True
    assert thumbnails.mark_thumbnail(settings, "cyber_kavach", ok=False, now=now) is False  # no second note
    assert thumbnails.thumbnail_blocked(settings, "cyber_kavach", now + timedelta(hours=2))
    assert not thumbnails.thumbnail_blocked(settings, "cyber_kavach", now + timedelta(hours=25))
    thumbnails.mark_thumbnail(settings, "cyber_kavach", ok=True)
    assert not thumbnails.thumbnail_blocked(settings, "cyber_kavach", now)


# --- the whole thumbnail, with fallbacks ----------------------------------------------------------------


class BriefLLM:
    def __init__(self, out):
        self.out = out

    def structured(self, system, messages, schema):
        return self.out


def _channel(settings):
    from src import channels

    return channels.get(settings, "main-en")


def test_failed_render_falls_back_to_the_plain_thumbnail(settings, tmp_path, monkeypatch):
    ch = _channel(settings)
    monkeypatch.setattr(thumbnails, "render", lambda spec, out: (_ for _ in ()).throw(thumbs.ThumbError("x")))
    out, info = thumbnails.make(settings, BriefLLM(ThumbBrief(hook="Never Do This", visual="phone")), 1,
                                ch.slug, TITLE, "", [], tmp_path, old_text="AADHAAR UPDATE")  # fmt: skip
    assert out.is_file() and info["thumb_problems"] == ["x"]
    assert info["thumb_brief"]["hook"] == "Never Do This"


def test_bad_brief_is_replaced_by_the_safe_one(settings, tmp_path, monkeypatch):
    ch = _channel(settings)
    drawn = []
    monkeypatch.setattr(
        thumbnails, "render", lambda spec, out: drawn.append(spec) or thumbs.Result(out, [], {})
    )
    _, info = thumbnails.make(settings, BriefLLM(ThumbBrief(hook="x", visual="y")), 1, ch.slug, TITLE, "", [],
                              tmp_path)  # fmt: skip
    assert drawn[0].hook == "Update Aadhaar Mobile"
    assert info["thumb_brief"]["hook"] == "Update Aadhaar Mobile"


@pytest.mark.skipif(not shutil.which("swiftc") or not Path(thumbs.chrome() or "/nonexistent").exists(),
                    reason="needs Chrome")  # fmt: skip
def test_real_render_passes_the_quality_gate(tmp_path):
    r = thumbs.render(thumbs.ThumbSpec(hook="पुराना नंबर? खतरा!", kicker="आधार", template="document"),
                      tmp_path / "t.jpg")  # fmt: skip
    assert r.ok, r.problems
    assert r.path.stat().st_size < thumbs.MAX_BYTES
    with Image.open(r.path) as im:
        assert im.size == thumbs.SIZE


def test_shorts_cover_is_vertical_and_has_no_plain_fallback(settings, tmp_path, monkeypatch):
    ch = _channel(settings)
    page = thumbs.html(thumbs.ThumbSpec(hook="नकली पुलिस कॉल!", vertical=True, channel_name="X", face=None))
    assert "height:1920px" in page
    monkeypatch.setattr(thumbnails, "render", lambda spec, out: (_ for _ in ()).throw(thumbs.ThumbError("x")))
    out, _ = thumbnails.make(settings, BriefLLM(ThumbBrief(hook="Never Do This", visual="phone")), 1,
                             ch.slug, TITLE, "", [], tmp_path, vertical=True)  # fmt: skip
    assert out is None  # YouTube picks a frame rather than a 16:9 image on a Short


def test_shorts_cover_keeps_clear_of_the_shorts_buttons():
    spec = thumbs.ThumbSpec(hook="x", vertical=True)
    under_buttons = {"hook": {"fs": 140, "ok": True, "box": [50, 1300, 1000, 1500], "lines": 2}}
    img = Image.new("RGB", thumbs.V_SIZE)
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
        img.save(f.name)
        assert any("Shorts buttons" in p for p in thumbs.check(spec, under_buttons, Path(f.name)))


# --- backfill -------------------------------------------------------------------------------------------


class _Status:
    def __init__(self, status):
        self.status = status

    def channels(self):
        return self

    def list(self, **kw):
        return self

    def execute(self):
        return {"items": [{"status": {"longUploadsStatus": self.status}}]}


def _published(settings, vid: int, fmt: str, slug: str = "main-en"):
    from src import db

    with db.session(settings.db_path) as ses:
        ses.add(db.Video(id=vid, format=fmt, status=db.VideoStatus.published, channel=slug,
                         plan={"working_title": "Update Aadhaar Mobile"}, artifacts={}))  # fmt: skip
        ses.flush()
        ses.add(db.Publication(video_id=vid, platform="youtube", external_id=f"yt{vid}", url="u",
                               status="published"))  # fmt: skip
    folder = settings.data_path / "videos" / f"{vid:05d}"
    folder.mkdir(parents=True)
    (folder / "timeline.json").write_text(json.dumps({"segments": [{"narration": SCRIPT}]}))


def _ctx(make_ctx, status):
    from tests.fakes import FakePublisher

    pub = FakePublisher()
    pub.yt = _Status(status)
    return make_ctx(youtube_publisher=pub), pub


def _draw(monkeypatch):
    def fake_render(spec, out):
        out.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", spec.size).save(out)
        return thumbs.Result(out, [], {})

    monkeypatch.setattr(thumbnails, "render", fake_render)


def test_backfill_draws_and_sets_covers_and_thumbnails_on_a_verified_channel(settings, make_ctx, monkeypatch):
    _published(settings, 1, "long")
    _published(settings, 2, "short")
    _draw(monkeypatch)
    ctx, pub = _ctx(make_ctx, "allowed")
    lines = thumbnails.backfill(ctx, llm=BriefLLM(brief(hook="Old Number Danger")))  # main-en is English
    assert sorted(v for v, _ in pub.thumbs) == ["yt1", "yt2"]
    with Image.open(dict(pub.thumbs)["yt2"]) as im:
        assert im.size == thumbs.V_SIZE  # the Short got a vertical cover
    assert any("set on YouTube" in line for line in lines)
    assert thumbnails.backfill(ctx, llm=BriefLLM(brief())) == []  # already set: nothing again


def test_backfill_skips_unverified_channels_without_spending_thumbnail_units(settings, make_ctx, monkeypatch):
    _published(settings, 1, "long")
    _draw(monkeypatch)
    ctx, pub = _ctx(make_ctx, "eligible")
    thumbnails.backfill(ctx, llm=BriefLLM(brief()))
    assert pub.thumbs == []
    assert thumbnails.thumbnail_blocked(settings, "main-en")


def test_backfill_waits_when_the_cloud_writers_are_out(settings, make_ctx, monkeypatch):
    class Out:
        def structured(self, *a, **k):
            raise RuntimeError("limit")

    _published(settings, 1, "long")
    _draw(monkeypatch)
    ctx, pub = _ctx(make_ctx, "allowed")
    lines = thumbnails.backfill(ctx, llm=Out())
    assert pub.thumbs == [] and any("cloud writers are out" in line for line in lines)
