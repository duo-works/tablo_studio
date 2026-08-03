"""Streamlit session_state yönetimi.

Tüm anahtarlar `tablo_` önekiyle tutulur; MoneyPrinterTurbo'nun kendi WebUI
state'iyle çakışma olmaz (ayrı süreç olsalar bile isim disiplini korunur).

Pahalı işlemlerin sonucu her zaman DİSKE yazılır; session_state yalnızca
diskteki durumun önbelleğidir. Streamlit yeniden başlarsa proje kaybolmaz.
"""

from __future__ import annotations

from typing import Any, Optional

import streamlit as st

from tablo.models import CandidateSearchResult
from tablo.project_manager import TabloProjectManager

DEFAULTS: dict[str, Any] = {
    "tablo_subject": "",
    "tablo_duration": 60,
    "tablo_providers": ["met", "artic"],
    "tablo_project_slug": "",
    "tablo_search_running": False,
    "tablo_last_error": "",
    "tablo_show_rejected": False,
    "tablo_storyboard_warnings": [],
    "tablo_framing_warnings": [],
}


def init_state() -> None:
    for key, value in DEFAULTS.items():
        st.session_state.setdefault(key, value)


def get_manager() -> Optional[TabloProjectManager]:
    """Aktif projeyi diskten yükler. Proje yoksa None."""
    slug = st.session_state.get("tablo_project_slug", "")
    if not slug:
        return None
    try:
        return TabloProjectManager.load(slug)
    except FileNotFoundError:
        # Klasör dışarıdan silinmişse state'i temizle.
        st.session_state["tablo_project_slug"] = ""
        return None


def set_manager(manager: TabloProjectManager) -> None:
    st.session_state["tablo_project_slug"] = manager.project.slug


def get_candidates() -> Optional[CandidateSearchResult]:
    """Aday sonuçlarını diskten okur (session_state'e güvenmez)."""
    manager = get_manager()
    if manager is None:
        return None
    return manager.load_candidates()
