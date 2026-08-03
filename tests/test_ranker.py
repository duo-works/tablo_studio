"""Puanlama sistemi testleri."""

from __future__ import annotations

from tablo.models import ArtworkCandidate, ImageInfo, LicenseInfo
from tablo.research.artwork_ranker import (
    MULTI_FIGURE_KEYWORDS,
    _count_hits,
    rank_candidates,
    score_candidate,
)

PD = LicenseInfo(is_public_domain=True, license_name="CC0 1.0 (Public Domain)", evidence="test")


def build(source_id: str, title: str, tags=None, description="", width=3000, height=3500, **kw):
    return ArtworkCandidate(
        source_id=source_id,
        provider="met",
        object_id=source_id.split(":")[1],
        title=title,
        description=description,
        tags=tags or [],
        image=ImageInfo(url="https://example.com/a.jpg", width=width, height=height),
        license=PD,
        **kw,
    )


def test_crowd_scene_scores_higher_than_plain_portrait():
    """MD şartı: tek yüzlü sade portreler varsayılan olarak düşük puanlanır."""
    crowd = build(
        "met:1",
        "The Battle of the Gladiators in the Roman Arena",
        tags=["battle", "warriors", "crowd", "soldiers", "roman", "spectators", "arena"],
        description="A large group of figures fighting before a crowd of spectators in a Roman arena.",
    )
    portrait = build(
        "met:2",
        "Portrait of a Young Man",
        tags=["portrait", "man"],
        description="Portrait of a young man.",
    )
    assert score_candidate(crowd).total > score_candidate(portrait).total
    assert score_candidate(portrait).penalties < 0


def test_portrait_with_multiple_figures_penalised_less():
    solo = build("met:3", "Portrait of a Lady", tags=["portrait"])
    group = build(
        "met:4",
        "Portrait of a Family with Children",
        tags=["portrait", "family", "children", "group"],
    )
    assert score_candidate(group).penalties > score_candidate(solo).penalties


def test_still_life_is_penalised():
    still_life = build("met:5", "Still Life with Fruit and Vase", tags=["still life", "fruit", "vase"])
    assert score_candidate(still_life).penalties < 0


def test_resolution_component_scales_with_megapixels():
    small = build("met:6", "Battle Scene", width=1300, height=1600)
    large = build("met:7", "Battle Scene", width=4000, height=5000)
    assert score_candidate(large).resolution > score_candidate(small).resolution
    # 12 MP üstü tam puan.
    assert score_candidate(large).resolution == 15.0


def test_vertical_images_favoured_for_crop():
    vertical = build("met:8", "Battle", width=2000, height=3000)     # oran 0.67
    wide = build("met:9", "Battle", width=4000, height=1800)         # oran 2.22
    assert score_candidate(vertical).crop_suitability > score_candidate(wide).crop_suitability


def test_metadata_quality_rewards_rich_records():
    poor = build("met:10", "Untitled")
    rich = build(
        "met:11",
        "The Siege of the City",
        artist="Jacques-Louis David",
        date_text="1789",
        tags=["siege", "war", "soldiers", "crowd", "city"],
        description="x" * 200,
    )
    assert score_candidate(rich).metadata_quality > score_candidate(poor).metadata_quality


def test_region_potential_grows_with_tag_variety():
    few = build("met:12", "Battle", tags=["battle"])
    many = build("met:13", "Battle", tags=[f"tag{i}" for i in range(15)])
    assert score_candidate(many).region_potential > score_candidate(few).region_potential
    assert score_candidate(many).region_potential == 8.0


def test_non_public_domain_always_scores_zero():
    """Kamu malı olmayan eser hiçbir koşulda seçime giremez."""
    candidate = build(
        "met:14",
        "The Great Battle with Crowds of Soldiers and Warriors",
        tags=["battle", "war", "crowd", "soldiers", "roman"],
    )
    candidate.license = LicenseInfo(is_public_domain=False, license_name="", evidence="telifli")
    ranked = rank_candidates([candidate])
    assert ranked[0].score == 0.0
    # Bileşen dökümü yine hesaplanır (şeffaflık), ama puan sıfırlanır.
    assert ranked[0].score_breakdown.total > 0


def test_rank_candidates_sorts_descending():
    items = [
        build("met:15", "Portrait of a Man", tags=["portrait"]),
        build(
            "met:16",
            "The Battle of Waterloo",
            tags=["battle", "war", "soldiers", "cavalry", "crowd"],
            description="Napoleonic history painting with many soldiers and horsemen.",
        ),
        build("met:17", "Still Life with Flowers", tags=["still life", "flowers"]),
    ]
    ranked = rank_candidates(items)
    assert ranked[0].source_id == "met:16"
    scores = [c.score for c in ranked]
    assert scores == sorted(scores, reverse=True)


def test_score_never_negative():
    awful = build("met:18", "Still Life Study Portrait", tags=["still life", "portrait", "study"], width=1200, height=1200)
    ranked = rank_candidates([awful])
    assert ranked[0].score >= 0.0


def test_breakdown_total_matches_sum():
    breakdown = score_candidate(build("met:19", "The Battle", tags=["battle", "crowd"]))
    manual = (
        breakdown.relevance
        + breakdown.narrative_richness
        + breakdown.resolution
        + breakdown.multi_figure
        + breakdown.context_depth
        + breakdown.crop_suitability
        + breakdown.region_potential
        + breakdown.metadata_quality
        + breakdown.penalties
    )
    assert abs(breakdown.total - manual) < 0.01


# =========================== Kelime sınırı eşleşmesi ========================


def test_keyword_matching_uses_word_boundaries():
    """Alt-dize eşleşmesi yanlış pozitif üretiyordu: 'men' -> 'women'/'ornaments'."""
    assert _count_hits("women at the window", MULTI_FIGURE_KEYWORDS) == 1  # yalnızca 'women'
    assert _count_hits("ornaments and monuments", MULTI_FIGURE_KEYWORDS) == 0
    assert _count_hits("a group of men", MULTI_FIGURE_KEYWORDS) == 2  # 'group' + 'men'
    assert _count_hits("abundance of light", MULTI_FIGURE_KEYWORDS) == 0  # 'dance' değil


def test_self_portrait_not_inflated_by_substring_matches():
    """Van Gogh otoportresi 'men'/'dance' alt-dizeleri yüzünden tam puan alıyordu."""
    vangogh = build(
        "met:20",
        "Self-Portrait",
        description=(
            "In 1886 Vincent van Gogh left his native Holland and settled in Paris, "
            "where his beloved brother Theo was a dealer in paintings. Van Gogh created "
            "at least twenty-four self-portraits during his two-year stay."
        ),
    )
    breakdown = score_candidate(vangogh)
    assert breakdown.multi_figure == 0.0
    assert breakdown.penalties <= -18.0


# =============================== Alaka puanı ================================


def test_relevance_rewards_query_match():
    relevant = build("met:21", "The Gladiator Fight in the Arena", tags=["gladiator", "arena"])
    irrelevant = build("met:22", "Distant View of Niagara Falls", tags=["waterfall"])
    assert score_candidate(relevant, "gladiator arena").relevance > 0
    assert score_candidate(irrelevant, "gladiator arena").relevance == 0.0


def test_title_match_worth_more_than_body_match():
    in_title = build("met:23", "The Gladiator", tags=[])
    in_body = build("met:24", "Untitled", description="a gladiator appears in the background")
    assert score_candidate(in_title, "gladiator").relevance > score_candidate(in_body, "gladiator").relevance


def test_completely_irrelevant_candidate_is_penalised():
    irrelevant = build(
        "met:25",
        "Distant View of Niagara Falls",
        tags=["waterfall", "landscape"],
        description="A wide view of the falls.",
    )
    without_query = score_candidate(irrelevant).penalties
    with_query = score_candidate(irrelevant, "gladiator arena").penalties
    assert with_query < without_query


def test_relevant_artwork_outranks_higher_resolution_irrelevant_one():
    """Alaka bileşeni olmadan alakasız ama büyük görseller listeyi ele geçiriyordu."""
    relevant = build(
        "met:26",
        "Gladiators Fighting in the Roman Arena",
        tags=["gladiator", "arena", "roman", "crowd", "combat"],
        description="Gladiators fight before a crowd of spectators in a Roman arena.",
        width=1500,
        height=2000,
    )
    irrelevant_huge = build(
        "met:27",
        "Distant View of Niagara Falls",
        tags=["landscape", "waterfall", "nature"],
        description="A panoramic landscape of the falls seen from afar.",
        width=10000,
        height=8000,
    )
    ranked = rank_candidates([irrelevant_huge, relevant], "gladiator arena")
    assert ranked[0].source_id == "met:26"


def test_empty_query_gives_no_relevance_and_no_penalty():
    """Konu girilmediğinde alaka cezası uygulanmamalı."""
    candidate = build("met:28", "The Battle", tags=["battle", "crowd", "soldiers"])
    breakdown = score_candidate(candidate, "")
    assert breakdown.relevance == 0.0
    # Alaka cezası yok; yalnızca diğer bileşenlerin cezaları olabilir.
    assert breakdown.penalties >= -12.0
