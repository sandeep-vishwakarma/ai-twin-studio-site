from src.memory_report import format_report


def test_report_shows_memory_model_and_production():
    text = format_report(
        12, 9.3, ["gemma4:12b (16.3 GB)"], {"running": True, "video_id": 5, "detail": "voicing 3/9"}, True
    )
    assert text.startswith("🔴 Memory")
    for part in ("Free: 12%", "Swap used: 9.3 GB", "gemma4:12b", "Blender: rendering", "#5 voicing 3/9"):
        assert part in text


def test_report_skips_what_it_could_not_read():
    text = format_report(None, None, None, {}, False)
    assert text.startswith("🟢 Memory") and "Free" not in text and "Production" not in text
    assert "between cycles" in format_report(50, 0.0, [], {"running": False}, False)
    assert "none loaded" in format_report(50, 0.0, [], {"running": False}, False)


def test_ssd_writes_are_counted_per_day_and_survive_a_reboot(tmp_path):
    from src.memory_report import ssd_written_today

    f = tmp_path / "ssd.json"
    assert ssd_written_today(f, 1000, "2026-12-30") == 0  # first reading of the day
    assert ssd_written_today(f, 1600, "2026-12-30") == 600
    assert ssd_written_today(f, 100, "2026-12-30") == 600  # rebooted: the counter restarts
    assert ssd_written_today(f, 400, "2026-12-30") == 900
    assert ssd_written_today(f, 500, "2026-12-31") == 0  # a new day
    assert ssd_written_today(f, None, "2026-12-31") is None


def test_report_shows_ssd_writes():
    assert "SSD written today: 250 GB" in format_report(50, 1.0, [], {}, False, 250e9)
