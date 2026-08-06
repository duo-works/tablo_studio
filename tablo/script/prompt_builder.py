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
6. KATALOG BİLGİSİ YASAK. Aşağıdaki türden hiçbir şey anlatıma GİRMEZ, yukarıda
   doğrulanmış bilgi olarak verilmiş olsa bile:
   - eserin hangi yıl hangi müze tarafından satın alındığı veya bağışlandığı
   - nerede, ne zaman sergilendiği; hangi koleksiyondan geçtiği
   - tuval ölçüleri, envanter numarası, malzeme dökümü
   - "hangi akıma/okula bağlanır", "hangi ressamı anımsatır" türü sanat tarihi
     sınıflandırması
   Bunlar izleyiciyi kaçıran bilgilerdir. Bir bilgi ancak insana dair bir şey
   söylüyorsa anlatıya girer.
7. EN AZ BİR SAHNE tablonun NE SÖYLEDİĞİNİ anlatsın: ölüm, ihanet, suçluluk,
   iktidar, arzu, pişmanlık, korku... İzleyici videoyu kapattığında aklında
   kalacak şey budur. Ressamın adı değil.
8. Akademik jargon yok. Konuşur gibi yaz, cümleler kısa olsun.
9. Hiçbir sahnenin anlatımı bir diğeriyle aynı olmasın.
10. Sahnelerin toplam metin uzunluğu yaklaşık {target_chars} karakter olsun
    (saniyede ~{cps:.0f} karakter okunuyor).
11. Sahnelerin hepsi aynı tonda olmasın: en az bir "legend" ya da
    "interpretation" sahnesi koy ki anlatı düz gitmesin.
12. Cümleler KISA olsun. Uzun cümle hem nefessiz okunuyor hem altyazıda
    ekranı kaplıyor. Tek bir cümle 12 kelimeyi geçmesin.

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


# İngilizce sürüm. Türkçesinin çevirisi değil, aynı kuralların İngilizce
# karşılığı: kanca uzunluğu, künye yasağı, mesaj sahnesi zorunluluğu ve cümle
# uzunluğu sınırı aynen korunuyor — bunlar yayınlanmış videolardan öğrenilmiş
# kurallar, dil değişince geçerliliklerini kaybetmiyorlar.
STORYBOARD_PROMPT_EN = """You are a storyteller who brings paintings to life. You are
NOT a dry documentary narrator; you speak like someone letting the viewer in on a secret.

Write a {duration}-second narration script in ENGLISH about the painting below.
Break it into scenes and tie each scene to a specific region of the painting.

PAINTING:
Title: {title}
Artist: {artist}
Date: {date_text}
Museum: {museum}

VERIFIED FACTS (with sources):
{facts_block}

TONE — the most important part:
- Your goal is to hold the viewer. Tell a story, do not recite information.
- Address the viewer as "you" and pull their eye to a detail inside the painting:
  "Look at this man's hand." / "Did you notice the woman behind him?"
- Build tension: curiosity first, answer second. Each scene should make the next one wanted.
- Write concrete and sensory. Not "a religious scene is depicted", but
  "The bread on the table is still uncut. Nobody has started eating."
- Legends, rumours, myths and period gossip are ALLOWED. Use them if they
  strengthen the story. Not every sentence must be documented.
- But never dress invention as documented fact: if it is a rumour, make that felt.
  "Legend has it..." is more striking than a flat assertion anyway.

TYPE OF CLAIM — the claim_type field of each scene:
  "fact"               Verified information from the list above.
                       evidence_ids REQUIRED. Valid ids: {valid_ids}
  "visual_observation" Something plainly visible in the painting. No source needed.
  "interpretation"     Your reading or inference. Do not write it as certain fact.
  "legend"             Legend, rumour, myth, period gossip, hearsay.
                       No source needed — use your own knowledge.
                       One condition: the sentence must contain a marker such as
                       "Legend has it", "It is said", "The story goes",
                       "Supposedly", "Some say".

STRUCTURE RULES:
1. Write {scene_count} scenes.
2. THE FIRST SCENE is a hook: AT MOST {hook_chars} CHARACTERS, one short sentence,
   pure curiosity. Example length: "This man is about to die." Give no information,
   only provoke.
3. The last scene must leave something behind: a question, a striking connection,
   or a line worth thinking about. Do not summarise.
4. Never mention a detail that is NOT ON SCREEN during that scene.
   Put what will be visible into the visual_target field.
5. Do not write like a museum label. Never build a credit sentence in the form
   "X's work titled Y, made in Z"; weave information into the story.
6. CATALOGUE INFORMATION IS BANNED. None of the following may enter the narration,
   even if given above as a verified fact:
   - the year a museum bought or was gifted the work
   - where and when it was exhibited; which collection it passed through
   - canvas dimensions, inventory number, material breakdown
   - art-historical classification such as "belongs to the X school",
     "recalls the painter Y"
   These drive viewers away. Information enters the story only if it says
   something about people.
7. AT LEAST ONE SCENE must say what the painting is ABOUT: death, betrayal, guilt,
   power, desire, regret, fear... That is what stays with the viewer after the video
   ends. Not the painter's name.
8. No academic jargon. Write the way people speak; keep sentences short.
9. No two scenes may share the same narration.
10. Total narration length should be about {target_chars} characters
    (roughly {cps:.0f} characters are read per second).
11. Do not keep every scene in the same register: include at least one "legend"
    or "interpretation" scene so the narration does not run flat.
12. Keep sentences SHORT. A long sentence is breathless to read and fills the
    screen as a caption. No single sentence may exceed 12 words.

Choose a camera motion for each scene. Allowed values:
static, zoom_in, zoom_out, pan_left, pan_right, pan_up, pan_down,
start_crop_to_end_crop, subtle_ken_burns
Use start_crop_to_end_crop by default.

Return ONLY valid JSON in the structure below. Add no commentary:
{{
  "title": "Title of the video",
  "scenes": [
    {{
      "scene_id": "scene_001",
      "order": 1,
      "narration": "English narration sentence.",
      "visual_target": "description of what appears on screen",
      "evidence_ids": [],
      "claim_type": "visual_observation | fact | interpretation | legend",
      "camera": {{"motion": "start_crop_to_end_crop"}}
    }}
  ]
}}"""

PROMPTS_BY_LANGUAGE = {"tr": STORYBOARD_PROMPT, "en": STORYBOARD_PROMPT_EN}


# Katalog/köken bilgisi işaretleri. Bu bilgiler doğrudur ama anlatıya girdiğinde
# videoyu müze sesli rehberine çeviriyor: Turner videosunda "1922'de Chicago
# Sanat Enstitüsü tarafından satın alındı" cümlesi tam bir sahneyi harcadı.
# Prompt'ta yasaklamak yetmiyordu; model önüne konan bilgiyi kullanma eğiliminde,
# bu yüzden bilgi hiç verilmiyor. facts.json'da durmaya devam ediyor.
PROVENANCE_MARKERS = (
    "satın al", "bağış", "koleksiyonuna", "koleksiyonundan", "envanter",
    "sergilendi", "sergilenmiş", "sergisinde", "müzesine geçti", "miras",
    "acquired", "purchased", "bequest", "gift of", "donated", "exhibited",
    "on loan", "provenance", "accession", "inventory number",
    "tuval ölçüleri", "boyutları", "ölçüleri:", "cm x", "× cm",
)


def is_provenance_fact(text: str) -> bool:
    lowered = text.casefold()
    return any(marker.casefold() in lowered for marker in PROVENANCE_MARKERS)


def format_facts_block(facts: list[Fact]) -> str:
    usable = [fact for fact in facts if not is_provenance_fact(fact.text)]
    # Hepsi elenirse bilgisiz kalmaktansa ham listeyle devam et.
    facts = usable or facts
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
    language: str = "tr",
) -> str:
    # Süreye göre makul sahne sayısı: 45 sn -> 8, 60 sn -> 9, 90 sn -> 11
    if scene_count <= 0:
        scene_count = max(7, min(12, round(duration_seconds / 7)))

    # Bilinmeyen dil sessizce Türkçeye düşmemeli: yanlış dilde üretilmiş bir
    # senaryo ancak videoyu izlerken fark edilir. Açık hata daha ucuz.
    şablon = PROMPTS_BY_LANGUAGE.get((language or "tr").lower())
    if şablon is None:
        raise ValueError(
            f"Desteklenmeyen anlatım dili: {language!r}. Geçerli: {sorted(PROMPTS_BY_LANGUAGE)}"
        )

    return şablon.format(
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
