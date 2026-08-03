"""Streamlit görsel bileşenleri."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import streamlit as st

from tablo.models import ArtworkCandidate, CandidateSearchResult, ScoreBreakdown

# Aşama sırası — MD'deki 12 adımlık akış. Aşama 6'da tüm adımlar aktif.
PIPELINE_STEPS = [
    ("Konu ve süre", True),
    ("Tablo kaynakları", True),
    ("Adayları bul", True),
    ("Tabloyu seç", True),
    ("Araştırma", True),
    ("Görsel bölgeler", True),
    ("Senaryo / storyboard", True),
    ("Sahne ve kadrajlar", True),
    ("Ses seçimi", True),
    ("Seslendirme", True),
    ("Önizleme", True),
    ("Final video", True),
]


STAGE_TO_STEP = {
    "created": 0,
    "candidates_found": 3,
    "artwork_selected": 4,
    "research_done": 5,
    "regions_done": 6,
    "storyboard_done": 7,
    "framing_done": 8,
    "audio_done": 10,
    "scenes_rendered": 11,
    "completed": 12,
}


def render_pipeline_progress(current_stage: str, completed_stages: Optional[list[str]] = None) -> None:
    """Akışın hangi adımında olunduğunu gösterir.

    Arayüzde senaryo (7) bölgelerden (6) ÖNCE üretiliyor ve bölge tespiti
    sonrası storyboard tekrar kaydediliyor. Yalnızca son aşamaya bakınca
    gösterge geri sayıyordu; bu yüzden tamamlanmış aşamaların en ilerisi
    esas alınır.
    """
    stages = list(completed_stages or [])
    stages.append(current_stage)
    reached = max((STAGE_TO_STEP.get(stage, 0) for stage in stages), default=0)

    lines = []
    for index, (label, enabled) in enumerate(PIPELINE_STEPS):
        if not enabled:
            icon = "⬜"
            label = f"{label} _(sonraki aşamalarda)_"
        elif index < reached:
            icon = "✅"
        elif index == reached:
            icon = "▶️"
        else:
            icon = "⬜"
        lines.append(f"{icon} **{index + 1}.** {label}")
    st.markdown("\n\n".join(lines))


def render_score_breakdown(breakdown: Optional[ScoreBreakdown]) -> None:
    if breakdown is None:
        st.caption("Puan dökümü yok.")
        return
    rows = {
        "Konuya uygunluk": breakdown.relevance,
        "Anlatı zenginliği": breakdown.narrative_richness,
        "Çözünürlük": breakdown.resolution,
        "Çoklu figür": breakdown.multi_figure,
        "Tarihsel bağlam": breakdown.context_depth,
        "9:16 kırpma uygunluğu": breakdown.crop_suitability,
        "Bölge potansiyeli": breakdown.region_potential,
        "Kayıt kalitesi": breakdown.metadata_quality,
        "Cezalar": breakdown.penalties,
    }
    st.dataframe(
        {"Bileşen": list(rows.keys()), "Puan": [round(v, 2) for v in rows.values()]},
        hide_index=True,
        width="stretch",
    )


def render_candidate_card(
    candidate: ArtworkCandidate,
    rank: int,
    *,
    on_select=None,
    selected: bool = False,
) -> None:
    """Tek bir aday tablo kartı: küçük görsel + künye + lisans + puan."""
    border_note = " ✅ **SEÇİLİ**" if selected else ""
    with st.container(border=True):
        image_col, info_col = st.columns([1, 2.2])

        with image_col:
            thumb = candidate.image.thumbnail_url or candidate.image.url
            if thumb:
                st.image(thumb, width="stretch")
            else:
                st.caption("Görsel yok")

        with info_col:
            st.markdown(f"### {rank}. {candidate.title or 'İsimsiz'}{border_note}")
            st.markdown(
                f"**Ressam:** {candidate.artist or 'Bilinmiyor'}  \n"
                f"**Tarih:** {candidate.date_text or 'Bilinmiyor'}  \n"
                f"**Müze:** {candidate.museum}  \n"
                f"**Çözünürlük:** {candidate.image.width}×{candidate.image.height} "
                f"({candidate.image.megapixels:.1f} MP)"
            )

            if candidate.license.is_verified:
                st.success(f"Lisans: {candidate.license.license_name}", icon="⚖️")
            else:
                st.error("Lisans doğrulanamadı — seçilemez", icon="⚠️")

            st.metric("Puan", f"{candidate.score:.1f}")

            if candidate.source_url:
                st.markdown(f"[Müze sayfasında aç ↗]({candidate.source_url})")

            if on_select is not None and candidate.license.is_verified:
                st.button(
                    "Bu tabloyu seç",
                    key=f"select_{candidate.source_id}",
                    type="primary" if not selected else "secondary",
                    on_click=on_select,
                    args=(candidate.source_id,),
                    width="stretch",
                )

        with st.expander("Ayrıntılar, puan dökümü ve kaynak bilgisi"):
            st.markdown(f"**Kaynak kimliği:** `{candidate.source_id}`")
            st.markdown(f"**Sınıflandırma:** {candidate.classification or '—'}")
            st.markdown(f"**Malzeme:** {candidate.medium or '—'}")
            st.markdown(f"**Bölüm:** {candidate.department or '—'}")
            if candidate.description:
                st.markdown(f"**Açıklama:** {candidate.description}")
            if candidate.tags:
                st.markdown("**Etiketler:** " + ", ".join(candidate.tags[:25]))
            st.markdown(f"**Lisans kanıtı:** {candidate.license.evidence or '—'}")
            st.markdown(f"**Orijinal görsel:** {candidate.image.url}")
            st.divider()
            render_score_breakdown(candidate.score_breakdown)


def render_search_stats(result: CandidateSearchResult) -> None:
    """Sağlayıcı istatistikleri ve elenen adaylar."""
    cols = st.columns(3)
    cols[0].metric("Uygun aday", len(result.eligible))
    cols[1].metric("Elenen", len(result.rejected))
    cols[2].metric("Kaynak sayısı", len({c.provider for c in result.candidates}))

    with st.expander("Sağlayıcı istatistikleri"):
        for provider_id, stats in result.provider_stats.items():
            st.markdown(
                f"**{provider_id}** — arama toplamı: {stats.get('search_total', 0)}, "
                f"çekilen: {stats.get('objects_fetched', 0)}, "
                f"tablo olmayan atlanan: {stats.get('non_painting_skipped', 0)}, "
                f"ayrıştırılan: {stats.get('parsed', 0)}"
            )
            for error in stats.get("errors", []):
                st.caption(f"⚠️ {error}")

    if result.rejected:
        with st.expander(f"Elenen {len(result.rejected)} eser ve nedenleri"):
            for candidate in result.rejected[:40]:
                st.markdown(
                    f"- **{candidate.title or candidate.source_id}** "
                    f"(`{candidate.source_id}`) — {', '.join(candidate.rejected_reasons)}"
                )


# ============================ Aşama 2 bileşenleri ===========================


def render_source_pack(pack) -> None:
    """Toplanan kaynaklar ve erişim sorunları."""
    st.caption(f"{len(pack.usable)} kullanılabilir kaynak")
    for source in pack.sources:
        icon = {"museum_api": "🏛️", "museum_page": "🏛️", "wikipedia": "📖", "wikidata": "🔗"}.get(
            source.type, "📄"
        )
        with st.expander(f"{icon} `{source.source_id}` — {source.title or source.publisher}"):
            if source.url:
                st.markdown(f"[Kaynağı aç ↗]({source.url})")
            st.caption(f"Tür: {source.type} · {len(source.excerpt)} karakter")
            st.text(source.excerpt[:2000])

    for error in pack.errors:
        st.warning(error, icon="⚠️")


def render_research_result(result) -> None:
    """Doğrulanmış bilgiler — tür bazında ayrılmış olarak."""
    groups = (
        ("fact", "Doğrulanmış bilgiler", "Kaynakla doğrulanabilen bilgiler."),
        ("visual_observation", "Görsel gözlemler", "Tabloda gerçekten görülen unsurlar."),
        ("interpretation", "Yorumlar", "Kesin gerçek değil; yorum olarak sunulur."),
        ("legend", "Rivayetler", "Efsane ve söylentiler; kaynaklı değil, hikâye içindir."),
    )
    cols = st.columns(len(groups))
    for col, (claim_type, label, _) in zip(cols, groups):
        col.metric(label, len(result.by_type(claim_type)))

    for claim_type, label, description in groups:
        facts = result.by_type(claim_type)
        if not facts:
            continue
        st.markdown(f"**{label}** — _{description}_")
        for fact in facts:
            flag = " ⚠️ tartışmalı" if fact.disputed else ""
            evidence = " · ".join(f"`{e}`" for e in fact.evidence_ids) or "_kaynak: görsel gözlem_"
            st.markdown(f"- {fact.text}{flag}  \n  <small>{evidence}</small>", unsafe_allow_html=True)

    if result.warnings:
        with st.expander(f"Elenen {len(result.warnings)} bilgi"):
            for warning in result.warnings:
                st.caption(f"• {warning}")


def render_storyboard(storyboard, estimate_fn) -> None:
    """Sahne sahne senaryo."""
    total = sum(estimate_fn(s.narration) for s in storyboard.scenes)
    cols = st.columns(3)
    cols[0].metric("Sahne", len(storyboard.scenes))
    cols[1].metric("Tahmini süre", f"{total:.0f} sn")
    cols[2].metric("Hedef", f"{storyboard.target_duration_seconds} sn")

    st.markdown(f"### {storyboard.title}")

    type_labels = {
        "fact": ("📚", "tarihsel bilgi"),
        "visual_observation": ("👁️", "görsel gözlem"),
        "interpretation": ("💭", "yorum"),
        "legend": ("🕯️", "rivayet"),
    }

    for scene in sorted(storyboard.scenes, key=lambda s: s.order):
        icon, type_label = type_labels.get(scene.claim_type, ("•", scene.claim_type))
        with st.container(border=True):
            head, meta = st.columns([4, 1])
            with head:
                st.markdown(f"**{scene.order}.** {scene.narration}")
                if scene.visual_target:
                    st.caption(f"🎬 Ekranda: {scene.visual_target}")
                if scene.evidence_ids:
                    st.caption("Kaynak: " + " · ".join(f"`{e}`" for e in scene.evidence_ids))
            with meta:
                st.caption(f"{icon} {type_label}")
                st.caption(f"~{estimate_fn(scene.narration):.1f} sn")
                st.caption(f"📷 {scene.camera.motion}")


# ============================ Aşama 3 bileşenleri ===========================


MOTION_LABELS = {
    "static": "sabit",
    "zoom_in": "yakınlaş",
    "zoom_out": "uzaklaş",
    "pan_left": "sola kaydır",
    "pan_right": "sağa kaydır",
    "pan_up": "yukarı kaydır",
    "pan_down": "aşağı kaydır",
    "start_crop_to_end_crop": "genişten ayrıntıya",
    "subtle_ken_burns": "hafif Ken Burns",
}


def render_region_list(region_set, region_map_path=None) -> None:
    """Bulunan bölgeler ve tablo üzerindeki haritası."""
    method_labels = {
        "ollama": ("🤖", "görme modeli"),
        "heuristic": ("📐", "kompozisyon tahmini"),
        "manual": ("✋", "elle seçildi"),
    }
    icon, label = method_labels.get(region_set.method, ("•", region_set.method))

    cols = st.columns(3)
    cols[0].metric("Bölge", len(region_set.regions))
    cols[1].metric("Yöntem", label)
    cols[2].metric("Model", region_set.model_name or "—")

    if region_set.method == "heuristic":
        st.warning(
            "Bölgeler tablonun içeriğine değil, kompozisyon tahminine dayanıyor. "
            "Sahne kadrajlarını aşağıdan gözden geçirin.",
            icon="📐",
        )

    if region_map_path and Path(region_map_path).exists():
        st.image(str(region_map_path), caption="Bulunan bölgeler", width="stretch")

    with st.expander(f"{len(region_set.regions)} bölgenin ayrıntısı"):
        for region in region_set.regions:
            st.markdown(
                f"**`{region.id}`** {region.display_label}  \n"
                f"<small>güven {region.confidence:.2f} · "
                f"konum ({region.bbox.x:.2f}, {region.bbox.y:.2f}) "
                f"boyut {region.bbox.width:.2f}×{region.bbox.height:.2f}</small>",
                unsafe_allow_html=True,
            )
            if region.description:
                st.caption(region.description)
            if region.visible_details:
                st.caption("Görülenler: " + ", ".join(region.visible_details))
            if region.adjustments:
                st.caption("⚙️ " + "; ".join(region.adjustments))

    for warning in region_set.warnings:
        st.caption(f"⚠️ {warning}")


def render_scene_framing(
    scene, region_set, previews, on_region_change=None, on_motion_change=None
) -> None:
    """Tek sahnenin kadraj düzenleyicisi: önizleme + bölge + kamera hareketi."""
    with st.container(border=True):
        st.markdown(f"**{scene.order}.** {scene.narration}")
        if scene.visual_target:
            st.caption(f"🎬 {scene.visual_target}")

        preview_col, control_col = st.columns([1.4, 2])

        with preview_col:
            pair = previews.get(scene.scene_id) or {}
            start_img, end_img = pair.get("start"), pair.get("end")
            if start_img and end_img:
                a, b = st.columns(2)
                a.image(str(start_img), caption="başlangıç", width="stretch")
                b.image(str(end_img), caption="bitiş", width="stretch")
            else:
                st.caption("Önizleme yok")

        with control_col:
            options = region_set.ids
            current = scene.region_id if scene.region_id in options else (options[0] if options else None)
            if current is None:
                st.caption("Bölge yok")
                return

            def _label(region_id: str) -> str:
                region = region_set.get(region_id)
                return f"{region_id} — {region.display_label}" if region else region_id

            picked = st.selectbox(
                "Gösterilecek bölge",
                options=options,
                index=options.index(current),
                format_func=_label,
                key=f"region_{scene.scene_id}",
            )
            if picked != scene.region_id and on_region_change is not None:
                on_region_change(scene.scene_id, picked)

            motions = list(MOTION_LABELS.keys())
            motion_index = motions.index(scene.camera.motion) if scene.camera.motion in motions else 0
            motion = st.selectbox(
                "Kamera hareketi",
                options=motions,
                index=motion_index,
                format_func=lambda m: MOTION_LABELS.get(m, m),
                key=f"motion_{scene.scene_id}",
            )
            if motion != scene.camera.motion and on_motion_change is not None:
                on_motion_change(scene.scene_id, motion)

            if scene.camera.start_crop and scene.camera.end_crop:
                st.caption(
                    f"Kadraj {scene.camera.start_crop.width:.2f} → "
                    f"{scene.camera.end_crop.width:.2f} genişlik"
                )
