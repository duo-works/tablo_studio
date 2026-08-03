"""Tablo puanlama.

Aşama 1'de görsel model (Ollama) henüz devrede değil; puanlama METADATA
üzerinden yapılır: aranan konuya uygunluk, başlık, etiketler, konu terimleri,
açıklama, çözünürlük ve en-boy oranı.

Aşama 3'te vision modülü devreye girince `region_potential` bileşeni gerçek
bölge sayısıyla değiştirilecek — bu yüzden bileşenler ayrı ayrı tutuluyor.

Puan aralığı: 0-100 (ceza bileşeni negatif olabilir).
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable, Optional

from tablo.models import ArtworkCandidate, ScoreBreakdown

# Kalabalık / olay / çatışma anlatısı taşıyan eserler yüksek puan alır.
NARRATIVE_KEYWORDS = {
    "battle", "war", "combat", "fight", "siege", "cavalry", "soldier", "warrior",
    "gladiator", "arena", "duel", "conquest", "victory", "massacre", "revolt",
    "trial", "judgement", "judgment", "court", "tribunal", "execution", "martyr",
    "ceremony", "coronation", "procession", "festival", "carnival", "feast",
    "banquet", "wedding", "dance", "market", "fair", "harvest", "hunt", "hunting",
    "shipwreck", "storm", "rescue", "disaster", "fire", "flood", "plague",
    "myth", "mythology", "allegory", "god", "goddess", "nymph", "hero",
    "biblical", "crucifixion", "annunciation", "adoration", "last supper",
    "history painting", "genre scene", "daily life", "peasant", "tavern",
}

# Birden fazla figür barındırdığına işaret eden terimler.
MULTI_FIGURE_KEYWORDS = {
    "crowd", "group", "figures", "men", "women", "people", "soldiers", "warriors",
    "family", "children", "audience", "spectators", "assembly", "gathering",
    "procession", "battle", "feast", "banquet", "dance", "market", "village",
    "company", "troops", "riders", "horsemen",
}

# Anlatılacak tarihsel/toplumsal bağlam sinyalleri.
CONTEXT_KEYWORDS = {
    "roman", "greek", "egyptian", "medieval", "renaissance", "baroque",
    "revolution", "empire", "kingdom", "republic", "dynasty", "century",
    "napoleon", "caesar", "christ", "saint", "apostle", "pharaoh", "sultan",
    "ottoman", "byzantine", "crusade", "reformation", "colonial", "slavery",
    "industrial", "civil war", "history", "historical", "legend", "mythological",
}

# Anlatıya kapalı, tek odaklı eserler.
LOW_NARRATIVE_KEYWORDS = {
    "still life", "landscape", "seascape", "flowers", "fruit", "vase",
    "study", "sketch", "copy after", "fragment", "sampler", "ornament",
    "view of", "marine", "coast", "harbor", "harbour", "sunset", "moonlight",
}

# Anlatının ötesinde MESAJ taşıyan konular: izleyiciye insanlık hâline dair bir
# şey söyleyen, ahlaki veya varoluşsal yükü olan eserler. Bu terimler normal
# anlatı terimlerinin İKİ KATI ağırlık taşır.
#
# Neden ayrı bir liste: "shipwreck"/"storm" gibi terimler olay bildiriyor ama
# tek başına mesaj taşımıyor. Puslu bir Turner deniz manzarası bu terimlerle tam
# anlatı puanı alıp seçiliyor, sonra ortaya "1922'de müze satın aldı" cümleli
# bir senaryo çıkıyordu. İzleyiciyi tutan şey olay değil, olayın ne anlattığı.
MESSAGE_KEYWORDS = {
    "death", "dying", "mortality", "vanitas", "memento mori", "skull", "grave",
    "judgement", "judgment", "hell", "paradise", "damnation", "purgatory",
    "temptation", "sin", "confession", "penitent", "repentance", "forgiveness",
    "sacrifice", "martyrdom", "betrayal", "treason", "conspiracy", "oath",
    "revenge", "vengeance", "jealousy", "madness", "despair", "grief",
    "mourning", "lament", "suicide", "murder", "beheading", "torture",
    "justice", "tyranny", "freedom", "rebellion", "oppression", "exile",
    "prophecy", "vision", "dream", "fate", "destiny", "parable", "allegory",
    "seduction", "deception", "greed", "vanity", "pride", "folly", "wisdom",
    "farewell", "plague", "famine", "slavery", "massacre", "witch", "devil",
    "resurrection", "salvation", "prayer", "miracle", "curse", "punishment",
}

PORTRAIT_KEYWORDS = {"portrait", "self-portrait", "bust", "head of", "profile of"}

# Alaka hesabında anlam taşımayan kelimeler.
STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "and", "or", "with", "for",
    "to", "from", "by", "painting", "paintings", "art", "artwork", "scene",
    "ve", "ile", "bir", "tablo", "resim",
}


@lru_cache(maxsize=4096)
def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    r"""Kelime sınırlı desen.

    Alt-dize eşleşmesi yanlış sonuç veriyordu: 'men' -> 'women'/'ornaments',
    'dance' -> 'abundance'. Bu yüzden \b sınırı zorunlu.
    """
    return re.compile(rf"\b{re.escape(keyword)}\b")


def _count_hits(text: str, vocabulary: Iterable[str]) -> int:
    """Sözlükteki kaç terimin metinde KELİME OLARAK geçtiğini sayar."""
    return sum(1 for word in vocabulary if _keyword_pattern(word).search(text))


def _query_terms(query: str) -> list[str]:
    """Sorguyu anlamlı terimlere ayırır."""
    words = re.findall(r"[\w']+", (query or "").lower())
    return [w for w in words if len(w) > 2 and w not in STOPWORDS]


def _relevance_score(candidate: ArtworkCandidate, query: str) -> float:
    """0-22 puan. Adayın aranan konuyla gerçekten ilgili olması.

    Müze arama API'leri bulanık eşleşme yapıyor: "gladiator arena" araması
    Van Gogh otoportresi döndürebiliyor. Bu bileşen olmadan alakasız eserler
    yalnızca yüksek çözünürlükleri sayesinde listenin başına çıkıyordu.
    """
    terms = _query_terms(query)
    if not terms:
        return 0.0

    text = candidate.searchable_text
    title = candidate.title.lower()

    matched = sum(1 for term in terms if _keyword_pattern(term).search(text))
    title_hits = sum(1 for term in terms if _keyword_pattern(term).search(title))

    coverage = matched / len(terms)
    score = coverage * 16.0
    # Başlıkta geçmesi, açıklamanın derinlerinde geçmesinden çok daha güçlü sinyal.
    score += min(title_hits, 2) * 3.0
    return round(min(score, 22.0), 2)


def _resolution_score(candidate: ArtworkCandidate) -> float:
    """0-15 puan. 12 MP ve üzeri tam puan alır (kırpma sonrası hâlâ net)."""
    mp = candidate.image.megapixels
    if mp <= 0:
        return 0.0
    return round(min(mp / 12.0, 1.0) * 15.0, 2)


def _crop_suitability_score(candidate: ArtworkCandidate) -> float:
    """0-8 puan. 9:16 dikey kadraja kırpma kolaylığı.

    Dikey ve kareye yakın eserler avantajlı; çok geniş yatay eserlerde
    sahne bölgeleri kadraj dışında kalma riski taşır.
    """
    ratio = candidate.image.aspect_ratio
    if ratio <= 0:
        return 0.0
    if ratio <= 0.75:          # belirgin dikey
        return 8.0
    if ratio <= 1.05:          # kareye yakın
        return 7.2
    if ratio <= 1.45:          # hafif yatay
        return 5.6
    if ratio <= 1.9:           # klasik yatay tablo
        return 4.0
    if ratio <= 2.4:
        return 2.4
    return 0.8


def _narrative_score(text: str) -> float:
    """0-18 puan. Anlatılabilir olay yoğunluğu — mesaj taşıyan konular iki katı.

    Olay bildiren terim ("shipwreck") ile mesaj taşıyan terim ("betrayal")
    aynı ağırlıkta sayıldığında puslu bir deniz manzarası, insanı anlatan bir
    tablo kadar yüksek puan alıyordu.
    """
    hits = _count_hits(text, NARRATIVE_KEYWORDS) + 2 * _count_hits(text, MESSAGE_KEYWORDS)
    return round(min(hits / 5.0, 1.0) * 18.0, 2)


def _multi_figure_score(text: str) -> float:
    """0-12 puan. Birden fazla insan/nesne bulunması."""
    hits = _count_hits(text, MULTI_FIGURE_KEYWORDS)
    return round(min(hits / 3.0, 1.0) * 12.0, 2)


def _context_score(text: str) -> float:
    """0-10 puan. Tarihsel/mitolojik bağlam derinliği."""
    hits = _count_hits(text, CONTEXT_KEYWORDS)
    return round(min(hits / 3.0, 1.0) * 10.0, 2)


def _region_potential_score(candidate: ArtworkCandidate) -> float:
    """0-8 puan. Farklı sahne bölgesi çıkarma potansiyeli.

    Vision modeli gelene kadar vekil ölçüt: konu etiketi çeşitliliği.
    7+ ayrı bölge hedefi (kabul kriteri 8) için etiket zenginliği iyi bir
    ön göstergedir.
    """
    unique_tags = len({t.lower() for t in candidate.tags})
    return round(min(unique_tags / 12.0, 1.0) * 8.0, 2)


def _metadata_quality_score(candidate: ArtworkCandidate) -> float:
    """0-7 puan. Güvenilir kaynakta yeterli bilgi bulunması."""
    score = 0.0
    if candidate.artist:
        score += 1.75
    if candidate.date_text:
        score += 1.25
    if len(candidate.description) > 120:
        score += 2.5
    elif len(candidate.description) > 30:
        score += 1.25
    if len(candidate.tags) >= 4:
        score += 1.5
    return round(min(score, 7.0), 2)


def _penalty_score(candidate: ArtworkCandidate, text: str, query: str) -> float:
    """Negatif puan. Sade portre, anlatıya kapalı ve alakasız eserler."""
    penalty = 0.0

    is_portrait = any(_keyword_pattern(k).search(text) for k in PORTRAIT_KEYWORDS)
    if is_portrait:
        # Tek yüzlü sade portre varsayılan olarak düşük puanlanır (MD şartı).
        # Gerçek kalabalık işaretleri varsa ceza hafifler.
        if _count_hits(text, MULTI_FIGURE_KEYWORDS) <= 1:
            penalty -= 18.0
        else:
            penalty -= 8.0

    low_hits = _count_hits(text, LOW_NARRATIVE_KEYWORDS)
    penalty -= min(low_hits * 5.0, 12.0)

    # İnsansız manzara/deniz eseri: kamera yakınlaşacak bir yüz, anlatılacak bir
    # jest bulamıyor. Turner'ın puslu deniz manzarası tam olarak buydu — bölge
    # tespiti halüsinasyon gördü, senaryo künye bilgisine döndü. Olay bildiren
    # bir terim (shipwreck/storm) bulunması bunu telafi etmiyor, o yüzden ceza
    # anlatı bileşeninin tam puanına yakın tutuluyor.
    if low_hits and _count_hits(text, MULTI_FIGURE_KEYWORDS) == 0:
        penalty -= 16.0

    # Mesaj taşıyan hiçbir sinyal yoksa 45-90 sn'lik anlatının söyleyecek sözü
    # olmuyor; ortaya tarih ve künye sıralayan bir metin çıkıyor.
    if _count_hits(text, MESSAGE_KEYWORDS) == 0:
        penalty -= 6.0

    # Anlatı ve bağlam sinyali hiç yoksa 45-90 sn hikâye çıkarmak zor.
    if _count_hits(text, NARRATIVE_KEYWORDS) == 0 and _count_hits(text, CONTEXT_KEYWORDS) == 0:
        penalty -= 8.0

    # Sorgudaki hiçbir terim eserde geçmiyorsa müze API'sinin bulanık
    # eşleşmesine yakalanmışız demektir. Ceza, alaka bileşeninin tam puanından
    # (22) büyük tutulur: konuyla ilgili HERHANGİ bir eser, konuyla ilgisiz ama
    # daha yüksek çözünürlüklü/zengin kayıtlı bir eserin önünde gelmelidir.
    terms = _query_terms(query)
    if terms and not any(_keyword_pattern(t).search(text) for t in terms):
        penalty -= 30.0

    return round(penalty, 2)


def score_candidate(candidate: ArtworkCandidate, query: str = "") -> ScoreBreakdown:
    """Tek adayı puanlar ve bileşen dökümünü döner."""
    text = candidate.searchable_text
    return ScoreBreakdown(
        relevance=_relevance_score(candidate, query),
        narrative_richness=_narrative_score(text),
        resolution=_resolution_score(candidate),
        multi_figure=_multi_figure_score(text),
        context_depth=_context_score(text),
        crop_suitability=_crop_suitability_score(candidate),
        region_potential=_region_potential_score(candidate),
        metadata_quality=_metadata_quality_score(candidate),
        penalties=_penalty_score(candidate, text, query),
    )


def rank_candidates(
    candidates: list[ArtworkCandidate], query: str = ""
) -> list[ArtworkCandidate]:
    """Adayları puanlar (nesneleri yerinde günceller) ve puana göre sıralar."""
    for candidate in candidates:
        breakdown = score_candidate(candidate, query)
        candidate.score_breakdown = breakdown
        # Kamu malı olmayan eser hiçbir koşulda seçime giremez.
        candidate.score = 0.0 if not candidate.license.is_verified else max(breakdown.total, 0.0)
    return sorted(candidates, key=lambda c: c.score, reverse=True)
