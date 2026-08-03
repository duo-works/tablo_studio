from __future__ import annotations

from pathlib import Path

from tablo.audio.timeline_builder import SceneAudioResult, Timeline
from tablo.project_manager import TabloProjectManager
from tablo.research_models import Scene, Storyboard


def test_project_manager_saves_audio_stage_outputs(tmp_path: Path) -> None:
    manager = TabloProjectManager.create("Ses Testi", overwrite=True)
    manager.root = tmp_path / "ses-testi"
    manager.ensure_dirs()
    storyboard = Storyboard(
        title="Ses Testi",
        artwork_id="met:1",
        scenes=[
            Scene(
                scene_id="scene_001",
                order=1,
                narration="Birinci sahne.",
                claim_type="visual_observation",
                region_id="r1",
                audio_duration=1.0,
                start_time=0.0,
                end_time=1.0,
            )
        ],
    )
    timeline = Timeline(
        scenes=[SceneAudioResult("scene_001", manager.root / "audio" / "scene_001.mp3", 1.0)],
        narration_file=manager.root / "audio" / "narration.mp3",
        subtitle_file=manager.root / "subtitles" / "subtitles.srt",
        total_duration=1.0,
    )

    manager.save_audio_stage(storyboard, timeline)

    assert manager.load_storyboard().scenes[0].audio_duration == 1.0
    assert (manager.root / "audio" / "timeline.json").exists()
    assert manager.project.stage == "audio_done"
