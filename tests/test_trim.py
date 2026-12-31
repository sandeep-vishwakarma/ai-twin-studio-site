"""Long scripts a little over the runtime limit are trimmed instead of failing (#134 968s, #138 973s)."""

import itertools

from src.agents.post_maker import trim_to_runtime
from src.planner.guardrails import estimate_seconds
from src.planner.schema import Chapter, Segment


def _seg(i: int, kind: str = "b_roll") -> Segment:
    words = " ".join(f"w{i}x{k}" for k in range(16))  # 16 words ≈ 6.2 s
    return Segment(kind=kind, narration=words, visual_prompt="v", motion_prompt="m")


def _chapters(per_chapter: list[int], twin: bool = False) -> list[Chapter]:
    n = 0
    out = []
    for c, count in enumerate(per_chapter):
        segs = []
        for _ in range(count):
            segs.append(_seg(n, ("avatar" if n % 2 == 0 else "b_roll") if twin else "b_roll"))
            n += 1
        out.append(Chapter(title=f"ch{c}", segments=segs))
    return out


def _total(chapters: list[Chapter]) -> float:
    return sum(estimate_seconds(s.narration) for c in chapters for s in c.segments)


def test_slightly_long_script_is_trimmed_under_the_limit():
    ch = _chapters([20, 25, 30, 25, 20])  # 120 segments ≈ 738 s
    limit = _total(ch) - 15  # ~2% over
    first, last = list(ch[0].segments), list(ch[-1].segments)
    dropped = trim_to_runtime(ch, limit)
    assert dropped == 3
    assert _total(ch) <= limit
    assert ch[0].segments == first and ch[-1].segments == last  # hook and call to action untouched
    assert len(ch[2].segments) < 30  # the longest middle chapter gave lines first


def test_a_script_like_134_is_trimmed_instead_of_failing():
    ch = _chapters([20, 25, 30, 25, 20])
    limit = _total(ch) / 1.15  # ~15% over (#134: 1104s against 960s)
    assert trim_to_runtime(ch, limit) > 0
    assert _total(ch) <= limit


def test_far_too_long_script_is_left_to_fail():
    ch = _chapters([20, 25, 30, 25, 20])
    limit = _total(ch) / 1.3  # 30% over: rewriting is better than cutting almost a third
    assert trim_to_runtime(ch, limit) == 0
    assert sum(len(c.segments) for c in ch) == 120


def test_script_within_limit_is_unchanged():
    ch = _chapters([10, 10, 10])
    assert trim_to_runtime(ch, _total(ch) + 1) == 0


def test_presenter_mode_drops_pairs_so_kinds_keep_alternating():
    ch = _chapters([10, 12, 10], twin=True)
    trim_to_runtime(ch, _total(ch) - 3, twin=True)
    kinds = [s.kind for c in ch for s in c.segments]
    assert all(a != b for a, b in itertools.pairwise(kinds))
