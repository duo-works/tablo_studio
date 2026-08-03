"""Altyazı parçalama: uzun sahne anlatımı ekranı kaplamamalı."""

from __future__ import annotations

import pytest

from tablo.audio.timeline_builder import (
    MAX_CAPTION_LINE_CHARS,
    MAX_CAPTION_LINES,
    MIN_CAPTION_SECONDS,
    generate_scene_srt,
    scene_caption_cues,
    split_caption_units,
)
from tablo.research_models import Scene, Storyboard

LONG_NARRATION = (
    "Şu arkadaki tuhaf, kıvrımlı sütunları görüyor musunuz? "
    "Bu fantastik arka plan, ustanın başka hiçbir eserinde yok. "
    "Belki de bir asistanın hayal gücü."
)


def scene_with(narration: str, start: float = 0.0, end: float = 12.0) -> Scene:
    return Scene(
        scene_id="scene_001",
        order=1,
        narration=narration,
        claim_type="visual_observation",
        region_id="region_01",
        start_time=start,
        end_time=end,
        audio_duration=end - start,
    )


def line_counts(cues: list[tuple[float, float, str]]) -> list[int]:
    return [len(text.split("\n")) for _, _, text in cues]


# ------------------------------------------------------------------- bölme


def test_long_narration_becomes_multiple_cues() -> None:
    """Tek blok 12 saniye boyunca ekranın alt yarısını kaplıyordu."""
    assert len(split_caption_units(LONG_NARRATION)) > 1


def test_every_cue_fits_two_lines() -> None:
    cues = scene_caption_cues(scene_with(LONG_NARRATION))
    assert max(line_counts(cues)) <= MAX_CAPTION_LINES
    for _, _, text in cues:
        for line in text.split("\n"):
            assert len(line) <= MAX_CAPTION_LINE_CHARS


def test_ordinal_period_does_not_end_a_sentence() -> None:
    """`17. yüzyıl` altyazıyı `17.` ve `yüzyıl` diye ikiye bölüyordu."""
    units = split_caption_units("Turner 17. yüzyıl Hollanda deniz resmini anımsatıyor.")
    assert not any(unit.strip() == "17." for unit in units)


def test_sentences_are_preferred_split_points() -> None:
    units = split_caption_units("Bu ilk cümledir. Bu da ikinci cümledir.")
    assert units == ["Bu ilk cümledir.", "Bu da ikinci cümledir."]


def test_no_text_is_lost_when_splitting() -> None:
    """Eski kod ikinci satırdan sonrasını sessizce kırpıyordu."""
    units = split_caption_units(LONG_NARRATION)
    rejoined = " ".join(units)
    assert rejoined.replace(" ", "") == LONG_NARRATION.replace(" ", "")


def test_split_avoids_orphan_tail() -> None:
    """Açgözlü bölme son parçayı tek kelime bırakıyordu."""
    sentence = (
        "Bu canlı pazarlık anını 1837-38 yıllarında yağlı boyayla tuvale aktardı."
    )
    units = split_caption_units(sentence)
    assert all(len(unit.split()) > 1 for unit in units)


# ---------------------------------------------------------------- zamanlama


def test_cues_stay_inside_scene_boundaries() -> None:
    """Ses-görüntü hizası altyazı bölmesinden etkilenmemeli."""
    scene = scene_with(LONG_NARRATION, start=5.0, end=17.0)
    cues = scene_caption_cues(scene)
    assert cues[0][0] == pytest.approx(5.0)
    assert cues[-1][1] == pytest.approx(17.0)


def test_cues_are_contiguous() -> None:
    cues = scene_caption_cues(scene_with(LONG_NARRATION))
    for earlier, later in zip(cues, cues[1:]):
        assert earlier[1] == pytest.approx(later[0])


def test_short_units_are_merged_into_neighbours() -> None:
    """Yarım saniyelik yetim altyazı okunamıyor."""
    scene = scene_with("Turner, kompozisyonda alçak ufuk çizgisini seçti.", end=6.0)
    cues = scene_caption_cues(scene)
    assert all(end - start >= MIN_CAPTION_SECONDS for start, end, _ in cues)


def test_scene_without_timeline_is_rejected() -> None:
    scene = Scene(
        scene_id="scene_001",
        order=1,
        narration="Zamanı belli olmayan sahne.",
        claim_type="visual_observation",
        region_id="region_01",
    )
    with pytest.raises(ValueError):
        scene_caption_cues(scene)


# ------------------------------------------------------------------- SRT


def test_srt_numbering_is_continuous_across_scenes() -> None:
    storyboard = Storyboard(
        title="Test",
        artwork_id="met:1",
        scenes=[
            scene_with(LONG_NARRATION, 0.0, 12.0),
            Scene(
                scene_id="scene_002",
                order=2,
                narration=LONG_NARRATION,
                claim_type="visual_observation",
                region_id="region_02",
                start_time=12.0,
                end_time=24.0,
                audio_duration=12.0,
            ),
        ],
    )
    numbers = [
        int(block.splitlines()[0])
        for block in generate_scene_srt(storyboard).strip().split("\n\n")
    ]
    assert numbers == list(range(1, len(numbers) + 1))
