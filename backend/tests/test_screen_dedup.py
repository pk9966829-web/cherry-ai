from pathlib import Path

from PIL import Image

from pipeline import ScreenPipeline


def test_unchanged_screen_is_not_analyzed_again(tmp_path: Path):
    first = tmp_path / "one.png"
    second = tmp_path / "two.png"
    Image.new("RGB", (32, 18), "white").save(first)
    Image.new("RGB", (32, 18), "white").save(second)
    pipeline = ScreenPipeline(user_id="screen-dedup")
    stored = pipeline.process_image(str(first))
    assert stored["success"] is True
    skipped = pipeline.process_image(str(second))
    assert skipped["skipped"] is True
    assert skipped["reason"] == "unchanged_screen"
    assert len(pipeline.recent_screen_frames) == 1
    assert first.is_file()
    assert not second.exists()


def test_a_changed_screen_is_still_kept(tmp_path: Path):
    first = tmp_path / "one.png"
    second = tmp_path / "two.png"
    Image.new("RGB", (32, 18), "white").save(first)
    Image.new("RGB", (32, 18), "black").save(second)
    pipeline = ScreenPipeline(user_id="screen-change")
    pipeline.process_image(str(first))
    changed = pipeline.process_image(str(second))
    assert changed.get("skipped") is not True
    assert changed["observation"]["screen_changed"] is True
    assert second.is_file()
