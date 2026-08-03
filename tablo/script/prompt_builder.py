"""Storyboard prompt inşası.

Senaryo tek parça metin olarak istenmez; doğrudan yapılandırılmış sahne
listesi istenir. Böylece her sahne kendi kaynağı, görsel hedefi ve kamera
hareketiyle birlikte doğrulanabilir.
"""

from __future__ import annotations

from tablo.models import ArtworkCandidate
from tablo.research_models import Fact, SourcePack
from tablo.script.validators import CHARS_PER_SECOND

STORYBOARD_PROMPT = """Sen tabloların hikâyesini anlatan bir anlatıcısın. Kuru bir
belgesel spikeri DEĞİLSİN; karşısındakine bir sır verir gibi anlatan birisin.

Aşağıdaki tablo hakkında {duration} saniyelik Türkçe bir anlatım senaryosu yaz.
Senaryoyu sahnelere böl ve her sahneyi tablonun belirli bir bölgesiyle eşleştir.

TABLO:
Başlık: {title}
Ressam: {artist}
Tarih: {date_text}
Müze: {museum}

DOĞRULANMIŞ BİLGİLER (kaynaklı):
{facts_block}

ANLATIM TONU — en önemli kısım:
- Amacın izleyiciyi tutmak. Kuru bilgi aktarmak değil, hikâye anlatmak.
- İzleyiciye "siz" diye seslen, gözünü tablonun içindeki bir ayrıntıya çek:
  "Şu adamın eline bakın." / "Arkadaki kadını fark ettiniz mi?"
- Gerilim kur: önce merak, sonra cevap. Her sahne bir sonrakini merak ettirsin.
- Somut ve duyusal yaz. "Dinî bir sahne tasvir edilmiştir" değil,
  "Masadaki ekmek daha kesilmemiş; kimse yemeye başlamamış."
- Efsaneler, rivayetler, mitoloji, dönemin dedikoduları SERBEST. Anlatıyı
  güçlendiriyorsa kullan. Her cümlenin belgelenmiş olması gerekmiyor.
- Ama uydurmayı belgelenmiş gerçek gibi sunma: rivayetse rivayet olduğunu
  hissettir. Zaten "Rivayete göre..." demek, düz iddiadan daha etkileyici.

BİLGİNİN TÜRÜ — her sahnenin claim_type alanı:
  "fact"               Yukarıdaki listeden doğrulanmış bilgi.
                       evidence_ids ZORUNLU. Geçerli kimlikler: {valid_ids}
  "visual_observation" Tabloda gözle görülen şey. Kaynak gerekmez.
  "interpretation"     Senin yorumun, çıkarımın. Kesin gerçek gibi yazma.
  "legend"             Efsane, rivayet, mit, dönem dedikodusu, söylenti.
                       Kaynak GEREKMEZ — kendi bilgi dağarcığından kullanabilirsin.
                       Tek şart: cümlede "Rivayete göre", "Anlatılanlara göre",
                       "Efsane şöyle der", "Söylenir ki", "Kimilerine göre" gibi
                       bir ifade geçsin.

YAPI KURALLARI:
1. {scene_count} sahne yaz.
2. İLK SAHNE bir kanca olmalı: EN FAZLA {hook_chars} KARAKTER, tek kısa cümle,
   merak uyandıran. Örnek uzunluk: "Bu adam birazdan ölecek." Bilgi verme,
   sadece merak uyandır.
3. Son sahne izleyicide bir şey bıraksın: bir soru, bir çarpıcı bağlantı ya da
   üstünde düşündüren bir cümle. Özet çekme.
4. Bir sahnede, o sahnede EKRANDA GÖSTERİLMEYEN bir ayrıntıdan bahsetme.
   visual_target alanına o sahnede ekranda ne görüneceğini yaz.
5. Müze etiketi gibi yazma. "X ressamının Y adlı eseri, Z yapımı" biçiminde
   künye cümlesi KURMA; bilgiyi hikâyenin içine yedir.
6. Akademik jargon yok. Konuşur gibi yaz, cümleler kısa olsun.
7. Hiçbir sahnenin anlatımı bir diğeriyle aynı olmasın.
8. Sahnelerin toplam metin uzunluğu yaklaşık {target_chars} karakter olsun
   (saniyede ~{cps:.0f} karakter okunuyor).
9. Sahnelerin hepsi aynı tonda olmasın: en az bir "legend" ya da
   "interpretation" sahnesi koy ki anlatı düz gitmesin.

Her sahne için kamera hareketi seç. Kullanılabilir değerler:
static, zoom_in, zoom_out, pan_left, pan_right, pan_up, pan_down,
start_crop_to_end_crop, subtle_ken_burns
Varsayılan olarak start_crop_to_end_crop kullan.

SADECE aşağıdaki yapıda geçerli JSON döndür. Açıklama ekleme:
{{
  "title": "Videonun başlığı",
  "scenes": [
    {{
      "scene_id": "scene_001",
      "order": 1,
      "narration": "Türkçe anlatım cümlesi.",
      "visual_target": "ekranda görünecek unsurun tarifi",
      "evidence_ids": [],
      "claim_type": "visual_observation | fact | interpretation | legend",
      "camera": {{"motion": "start_crop_to_end_crop"}}
    }}
  ]
}}"""


def format_facts_block(facts: list[Fact]) -> str:
    if not facts:
        return "(doğrulanmış bilgi yok)"
    lines = []
    for fact in facts:
        evidence = ", ".join(fact.evidence_ids) or "kaynak yok"
        marker = " [TARTIŞMALI]" if fact.disputed else ""
        lines.append(f"- [{fact.id}] ({fact.claim_type}){marker} {fact.text}  (kaynak: {evidence})")
    return "\n".join(lines)


def build_storyboard_prompt(
    candidate: ArtworkCandidate,
    facts: list[Fact],
    pack: SourcePack,
    duration_seconds: int = 60,
    scene_count: int = 0,
) -> str:
    # Süreye göre makul sahne sayısı: 45 sn -> 8, 60 sn -> 9, 90 sn -> 11
    if scene_count <= 0:
        scene_count = max(7, min(12, round(duration_seconds / 7)))

    return STORYBOARD_PROMPT.format(
        duration=duration_seconds,
        title=candidate.title or "bilinmiyor",
        artist=candidate.artist or "bilinmiyor",
        date_text=candidate.date_text or "bilinmiyor",
        museum=candidate.museum or "bilinmiyor",
        facts_block=format_facts_block(facts),
        valid_ids=", ".join(f'"{s.source_id}"' for s in pack.usable) or "(yok)",
        scene_count=scene_count,
        target_chars=int(duration_seconds * CHARS_PER_SECOND),
        # Doğrulayıcı ilk sahne için 6 sn sınırı koyuyor; güvenli tarafta kalmak
        # üzere 3.5 sn karşılığı karakter isteniyor.
        hook_chars=int(3.5 * CHARS_PER_SECOND),
        cps=CHARS_PER_SECOND,
    )
