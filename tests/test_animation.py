"""Script-driven 3D animation (src/render/anim): plans, validation, caching, and the stock fallback."""

import json
from types import SimpleNamespace

import pytest

from src import channels
from src.agents.post_maker import PostMakerAgent, shot_kind
from src.llm import LLMError
from src.render import anim
from src.render.anim import AnimationError, AnimationPlan
from src.render.anim import scene_spec as S

LINES = ["एक तारा अपने ग्रह की हवा उड़ा रहा है।", "पृथ्वी का चुंबकीय कवच हमें बचाता है।"]
GOOD = {
    "fits": True,
    "scenes": [
        {
            "line": 1,
            "objects": [
                {"id": "sun", "type": "star", "place": "top_left", "color": "orange"},
                {"id": "p", "type": "planet", "kind": "barren", "place": "bottom_right"},
                {"id": "gas", "type": "atmosphere_escape", "target": "p", "away_from": "sun"},
            ],
            "camera": {"move": "push_in", "focus": "p"},
            "label": "",
        },
        {
            "line": 2,
            "objects": [
                {"id": "sun", "type": "star", "place": "far_left"},
                {"id": "earth", "type": "planet", "kind": "earth", "size": "large"},
                {"id": "f", "type": "magnetic_field", "target": "earth", "shield": True, "facing": "sun"},
            ],
            "camera": {"move": "push_in", "focus": "earth"},
            "label": "पृथ्वी",
        },
    ],
}


class PlanLLM:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, 0

    def structured(self, system, messages, schema, temperature=None):
        self.calls += 1
        if self.error:
            raise self.error
        return schema.model_validate(self.reply)


def test_validate_repairs_anything_outside_the_vocabulary():
    spec, notes = S.validate(
        {
            "objects": [
                {"id": "x", "type": "dinosaur"},
                {"id": "p", "type": "planet", "kind": "mars", "rings": True},
                {"id": "w", "type": "stellar_wind", "from": "nobody"},
            ],
            "camera": {"move": "spin wildly"},
        },
        5.0,
    )
    assert [o["type"] for o in spec["objects"]] == ["planet"]  # no star for the wind to come from
    assert spec["objects"][0]["rings"] is False  # rocky planets have no rings
    assert spec["camera"] == {"move": "push_in", "focus": "p"}
    assert any("dinosaur" in n for n in notes)
    empty, notes = S.validate({"objects": []}, 4.0)
    assert empty["objects"] == S.DEFAULT_SCENE["objects"] and "no usable bodies: default scene" in notes


def test_plan_gives_one_buildable_scene_per_line_and_varies_the_camera():
    specs = anim.plan_scenes(PlanLLM(GOOD), LINES, [5.5, 6.1])
    assert [s["duration"] for s in specs] == [5.5, 6.1]
    assert [s["seed"] for s in specs] == [100, 101]
    assert specs[1]["camera"]["move"] != "push_in"  # same move twice in a row is varied
    field = next(o for o in specs[1]["objects"] if o["type"] == "magnetic_field")
    assert field["target"] == "earth" and field["shield"] is True


@pytest.mark.parametrize(
    "llm, why",
    [
        (PlanLLM({"fits": False, "scenes": []}), "can't show this topic"),
        (PlanLLM(error=LLMError("quota")), "no scene plan"),
        (PlanLLM({"fits": True, "scenes": [{"line": 1, "objects": [], "camera": {}}]}), "nothing usable"),
    ],
)
def test_unsuitable_scripts_and_missing_writers_mean_no_animation(llm, why):
    with pytest.raises(AnimationError, match=why):
        anim.plan_scenes(llm, LINES, [5.0, 5.0])


def test_animation_plans_never_fall_back_to_the_mac_model(settings):
    with pytest.raises(LLMError):
        anim._NoMac().structured("s", [], AnimationPlan)
    assert isinstance(anim.cloud_writer(settings).mac, anim._NoMac)


def test_animate_reuses_the_plan_and_rendered_scenes_on_retry(settings, tmp_path, monkeypatch):
    blender = tmp_path / "Blender"
    blender.write_text("")
    settings.blender_bin = str(blender)
    rendered = []

    def fake_render(bin_, spec, work, out):
        rendered.append(out.name)
        out.write_bytes(b"mp4")
        return out

    monkeypatch.setattr(anim, "render_scene", fake_render)
    timeline = {
        "duration": 12,
        "segments": [{"index": 1, "narration": LINES[0]}, {"index": 2, "narration": LINES[1]}],
    }
    llm = PlanLLM(GOOD)
    clips, credits = anim.animate(settings, llm, tmp_path, 7, timeline, [5.5, 6.5])
    assert [c.name for c in clips] == ["scene_01.mp4", "scene_02.mp4"]
    assert [c["id"] for c in credits] == ["anim:7:0", "anim:7:1"] and shot_kind(credits) == "animated scenes"
    assert json.loads((tmp_path / "anim" / "scenes.json").read_text())["lines"] == LINES
    anim.animate(settings, llm, tmp_path, 7, timeline, [5.5, 6.5])
    assert llm.calls == 1  # the saved plan is reused


def test_missing_blender_is_an_animation_error(settings, tmp_path):
    settings.blender_bin = str(tmp_path / "nope")
    with pytest.raises(AnimationError, match="Blender not found"):
        anim.animate(settings, PlanLLM(GOOD), tmp_path, 1, {"segments": []}, [])


def test_visual_mode_is_a_channel_setting(settings):
    channels.update(settings, "aiguru-hi", {"visual_mode": "animation"})
    assert channels.get(settings, "aiguru-hi").visual_mode == "animation"
    with pytest.raises(ValueError, match="visual_mode"):
        channels.update(settings, "aiguru-hi", {"visual_mode": "cartoon"})


@pytest.mark.parametrize(
    "mode, fmt, animated, used",
    [
        ("animation", "short", True, "anim"),
        ("animation", "short", False, "stock"),  # animation failed: stock footage instead
        ("animation", "long", True, "stock"),  # long videos are not animated (hours of render)
        ("", "short", True, "stock"),
    ],
)
def test_render_uses_animation_only_where_switched_on(
    make_ctx, tmp_path, monkeypatch, mode, fmt, animated, used
):
    from src.agents import post_maker as pm

    folder = tmp_path / "item"
    folder.mkdir()
    (folder / "timeline.json").write_text(json.dumps({"duration": 4, "segments": [{"index": 1, "start": 0}]}))
    agent = PostMakerAgent(make_ctx())
    monkeypatch.setattr(agent.ctx, "item_dir", lambda vid: folder)
    monkeypatch.setattr(
        pm.channels, "of_video", lambda s, v: SimpleNamespace(content_type="explainer", visual_mode=mode)
    )
    calls = []
    monkeypatch.setattr(
        agent,
        "_animation",
        lambda *a: (calls.append("anim"), ([folder / "a.mp4"], [{}]) if animated else (None, []))[1],
    )
    monkeypatch.setattr(
        agent, "_stock_clips", lambda *a: (calls.append("stock"), ([folder / "s.mp4"], [{}]))[1]
    )
    monkeypatch.setattr(agent, "_compose", lambda *a: calls.append("compose"))
    agent.render(SimpleNamespace(id=1, format=fmt))
    assert calls[-2] == used and calls[-1] == "compose"
