"""Tablo Modu yapılandırması.

MoneyPrinterTurbo'nun config.toml'una DOKUNULMAZ. Burada yalnızca Tablo
Modu'na özgü ayarlar tutulur; MPT ayarları (LLM, ses, altyazı) çalışma anında
mpt_bridge üzerinden MPT'nin kendi config'inden okunur.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = PROJECT_ROOT / "config.toml"
EXAMPLE_CONFIG_FILE = PROJECT_ROOT / "config.example.toml"


@dataclass
class SearchConfig:
    """Aday bulma ve filtreleme eşikleri."""

    providers: list[str] = field(default_factory=lambda: ["met", "artic"])
    # Sağlayıcı başına incelenecek ham obje sayısı (API çağrısı maliyeti).
    per_provider_fetch: int = 40
    # Kullanıcıya gösterilecek aday sayısı.
    display_count: int = 5
    # 1080x1920 render için alt sınır: kırpma sonrası bile net kalmalı.
    min_width: int = 1200
    min_height: int = 1200
    min_megapixels: float = 2.0
    # Panorama/friz gibi aşırı yatay eserler 9:16'ya kırpılamaz.
    max_aspect_ratio: float = 3.0
    min_aspect_ratio: float = 0.25
    request_timeout: int = 20
    max_retries: int = 3
    # Boyutu API'den gelmeyen görsellerde ilk baytları okuyup ölçme.
    probe_image_size: bool = True
    probe_timeout: int = 15
    cache_ttl_hours: int = 168  # 1 hafta


@dataclass
class PathConfig:
    storage_dir: Path = PROJECT_ROOT / "storage"
    projects_dir: Path = PROJECT_ROOT / "storage" / "tablo_projects"
    cache_dir: Path = PROJECT_ROOT / "storage" / "cache"


@dataclass
class MPTConfig:
    """MoneyPrinterTurbo kurulumunun yeri. Boşsa otomatik aranır."""

    root: str = ""


@dataclass
class VisionConfig:
    """Görsel bölge analizi (Ollama)."""

    # Öncelikli model. Düşük donanımda "qwen2.5vl:3b" kullanılabilir.
    model: str = "qwen2.5vl:7b"
    base_url: str = "http://127.0.0.1:11434"
    # Büyük modeller CPU'ya taşarken yavaşlıyor; cömert tutuluyor.
    timeout: int = 600
    min_regions: int = 7  # kabul kriteri 8: en az 7 ayrı bölge
    max_regions: int = 12
    # Ollama yoksa uygulama çökmez; bu bayrak yedek tespiti açar.
    allow_fallback: bool = True


@dataclass
class VoiceConfig:
    """Seslendirme varsayılanları.

    Varsayılan ses bilerek `tr-TR-*` değil: Microsoft'un "MultilingualNeural"
    serisi Türkçeyi de okuyor ve tonlaması `tr-TR-AhmetNeural`e göre belirgin
    şekilde daha doğal — robotik tını asıl oradan geliyordu.
    """

    default_voice: str = "de-DE-FlorianMultilingualNeural-Male"
    default_rate: float = 1.0
    # Sahneler arası sessizlik (saniye).
    gap_seconds: float = 0.15


@dataclass
class ScriptConfig:
    """Senaryo üretimi.

    `language` anlatımın dilidir, arayüzün değil. Kaynaklar zaten İngilizce
    toplanıyor (`source_collector` hepsini `language="en"` ile çekiyor); Türkçe
    üretimde araya bir çeviri katmanı giriyor, İngilizce üretimde o katman
    tamamen düşüyor.

    Varsayılan İNGİLİZCE: kanal yabancı izleyiciye üretiyor. Türkçe hâlâ
    destekleniyor ama tek tek istendiğinde (`--dil tr`), varsayılan olarak değil.
    """

    language: str = "en"


@dataclass
class TabloConfig:
    search: SearchConfig = field(default_factory=SearchConfig)
    paths: PathConfig = field(default_factory=PathConfig)
    mpt: MPTConfig = field(default_factory=MPTConfig)
    vision: VisionConfig = field(default_factory=VisionConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    script: ScriptConfig = field(default_factory=ScriptConfig)
    # Otomatik konu seçiminde kullanılacak tohum konular (Aşama 2'de LLM devralır).
    auto_topics: list[str] = field(default_factory=list)

    def ensure_dirs(self) -> None:
        for d in (self.paths.storage_dir, self.paths.projects_dir, self.paths.cache_dir):
            d.mkdir(parents=True, exist_ok=True)


# config.toml okunamazsa veya `[search] auto_topics` silinmişse devreye giren
# yedek liste. config.toml'daki listeyle AYNI ZEVKTE tutulmalı: eski sürüm
# "shipwreck storm at sea", "market scene daily life" gibi olay bildiren ama
# mesaj taşımayan konular içeriyordu ve sistem sessizce o zevke geri dönüyordu.
# Kuru, künye sıralayan senaryoları üreten liste tam olarak buydu.
DEFAULT_AUTO_TOPICS = [
    "judith beheading holofernes betrayal",
    "salome head of john the baptist",
    "the temptation of saint anthony",
    "last judgement hell damned souls",
    "vanitas skull mirror mortality",
    "death of a hero final moments",
    "prodigal son return forgiveness",
    "judas betrayal kiss last supper",
    "medusa perseus severed head",
    "saturn devouring his son",
    "the rape of proserpina abduction",
    "witches sabbath goya nightmare",
    "prometheus punishment eagle",
    "cain and abel first murder",
    "the martyrdom of a saint execution",
    "lucretia suicide honour",
    "narcissus reflection vanity",
    "the scapegoat sacrifice wilderness",
]


def _apply_section(obj: Any, data: dict[str, Any]) -> None:
    """TOML bölümündeki bilinen alanları dataclass'a yazar, bilinmeyeni yok sayar."""
    for key, value in data.items():
        if hasattr(obj, key):
            current = getattr(obj, key)
            if isinstance(current, Path):
                value = Path(value)
            setattr(obj, key, value)


@lru_cache(maxsize=1)
def load_config() -> TabloConfig:
    cfg = TabloConfig()
    cfg.auto_topics = list(DEFAULT_AUTO_TOPICS)

    raw: dict[str, Any] = {}
    if CONFIG_FILE.exists():
        with CONFIG_FILE.open("rb") as f:
            raw = tomllib.load(f)

    if "search" in raw:
        _apply_section(cfg.search, raw["search"])
    if "paths" in raw:
        _apply_section(cfg.paths, raw["paths"])
    if "mpt" in raw:
        _apply_section(cfg.mpt, raw["mpt"])
    if "vision" in raw:
        _apply_section(cfg.vision, raw["vision"])
    if "voice" in raw:
        _apply_section(cfg.voice, raw["voice"])
    if "script" in raw:
        _apply_section(cfg.script, raw["script"])
    # auto_topics config.toml'da [search] bölümünün İÇİNDE duruyor; yalnızca kök
    # seviyeye bakmak kullanıcının düzenlediği listeyi sessizce yok sayıyordu.
    topics = raw.get("auto_topics") or (raw.get("search") or {}).get("auto_topics")
    if topics:
        cfg.auto_topics = list(topics)

    # Ortam değişkeni her zaman dosyayı ezer (CI ve taşınabilir kurulum için).
    env_root = os.environ.get("MPT_ROOT", "").strip()
    if env_root:
        cfg.mpt.root = env_root

    cfg.ensure_dirs()
    return cfg


def reset_config_cache() -> None:
    """Testlerde ve config değişikliğinden sonra yeniden okumak için."""
    load_config.cache_clear()
