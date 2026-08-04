"""Aynı konunun ve aynı eserin ikinci kez seçilmemesi."""

from __future__ import annotations

import json

import pytest

from tablo.config import DEFAULT_AUTO_TOPICS, load_config
from tablo.research.artwork_search import (
    _topic_is_used,
    pick_auto_topic,
    used_artwork_ids,
    used_topic_slugs,
)


def make_project(slug: str, source_id: str | None = None) -> None:
    root = load_config().paths.projects_dir / slug
    root.mkdir(parents=True, exist_ok=True)
    payload: dict = {"slug": slug, "stage": "completed"}
    if source_id:
        payload["selected_artwork"] = {"source_id": source_id, "title": "Test"}
    (root / "project.json").write_text(json.dumps(payload), encoding="utf-8")


# ------------------------------------------------------------------- konular


def test_embedded_fallback_matches_config_taste() -> None:
    """config.toml okunamazsa sistem sessizce eski, kuru konulara donuyordu."""
    assert sorted(DEFAULT_AUTO_TOPICS) == sorted(load_config().auto_topics)


def test_used_topic_is_not_picked_again() -> None:
    topics = load_config().auto_topics
    for topic in topics[:-1]:
        make_project(topic.replace(" ", "-"))
    remaining = topics[-1]
    assert pick_auto_topic(seed=1) == remaining


def test_prefix_counts_as_the_same_topic() -> None:
    """`judith-beheading-holofernes` projesi, `... betrayal` konusunu kapsar."""
    assert _topic_is_used(
        "judith beheading holofernes betrayal", {"judith-beheading-holofernes"}
    )


def test_unrelated_topic_is_not_filtered() -> None:
    assert not _topic_is_used("narcissus reflection vanity", {"judith-beheading"})


def test_short_slug_does_not_swallow_unrelated_topics() -> None:
    """Onek eslesmesi tire siniri arar; `medusa` `medusa-x` disini elememeli."""
    assert not _topic_is_used("medusa perseus severed head", {"medusaic-dream"})


def test_exhausted_list_still_returns_a_topic() -> None:
    """Uretimi tamamen durdurmak, tekrar etmekten daha kotu bir davranis."""
    for topic in load_config().auto_topics:
        make_project(topic.replace(" ", "-"))
    assert pick_auto_topic(seed=3) in load_config().auto_topics


def test_empty_topic_list_is_rejected(monkeypatch) -> None:
    monkeypatch.setattr(load_config(), "auto_topics", [])
    with pytest.raises(ValueError):
        pick_auto_topic()


# -------------------------------------------------------------------- eserler


def test_used_artwork_ids_are_collected() -> None:
    make_project("bir-proje", "artic:4575")
    make_project("baska-proje", "met:436105")
    assert used_artwork_ids() == {"artic:4575", "met:436105"}


def test_project_does_not_count_its_own_artwork() -> None:
    """force ile yeniden uretirken sistem kendi tablosunu atlamamali."""
    make_project("bir-proje", "artic:4575")
    make_project("baska-proje", "met:436105")
    assert used_artwork_ids(exclude_slug="bir-proje") == {"met:436105"}


def test_project_without_selection_is_ignored() -> None:
    make_project("yarim-kalmis")
    assert used_artwork_ids() == set()


def test_corrupt_project_file_does_not_stop_production() -> None:
    make_project("saglam", "artic:4575")
    root = load_config().paths.projects_dir / "bozuk"
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text("{ bu gecerli json degil", encoding="utf-8")
    assert used_artwork_ids() == {"artic:4575"}


def test_no_projects_yet_is_not_an_error() -> None:
    assert used_topic_slugs() == set()
    assert used_artwork_ids() == set()
