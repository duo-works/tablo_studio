# Tablo Modu

Müze tablolarından otomatik anlatım videosu üreten, **MoneyPrinterTurbo'ya
bağımlı ama ondan bağımsız** bir pipeline.

> **Durum: altı aşamanın tamamı bitti** — tablo bulma/seçme + kaynak
> araştırması + senaryo/storyboard + görsel bölge analizi + 9:16 kadraj hesabı +
> MPT voice adapter + sahne sahne TTS/timeline/SRT + kamera hareketli sahne MP4
> render + ses/altyazılı final video + tek tıkla tam otomatik üretim.

## Temel ilke: MoneyPrinterTurbo'ya dokunulmaz

Bu proje MPT klasöründe **hiçbir dosyayı değiştirmez**. MPT'yi bir kütüphane
gibi kullanır: `tablo/mpt_bridge.py` MPT kökünü bulup `sys.path`'e ekler, ses /
LLM / altyazı servisleri oradan import edilir.

Sonuç:
- Normal MoneyPrinterTurbo ve mevcut YouTube otomasyonun etkilenmez
- MPT güncellense bile bu proje bozulmaz
- Aynı `config.toml`, aynı sesler, aynı LLM sağlayıcısı kullanılır
- Ayrı portta (8510) çalışır; MPT WebUI 8501'de çalışmaya devam eder

## Çalıştırma

```bash
cd C:/Users/Ömer/Desktop/vid/video-uretim/tablo_studio && ./run_webui.cmd
```

Tarayıcıda <http://localhost:8510> açılır. Kendi venv'i yoktur — MPT'nin
venv'ini kullanır.

Bir projeye doğrudan dönmek için: `http://localhost:8510/?proje=<slug>`

İki kullanım yolu var:

- **⚡ Tam otomatik üret** — konuyu yazıp tek düğmeye basarsınız; sistem tablo
  bulmadan `final.mp4`'e kadar her adımı kendi yapar (~8-12 dk).
- **Adım adım** — her aşamanın çıktısını görüp kadrajı, sahne eşleşmesini ve
  sesi elle düzeltirsiniz.

İkisi aynı proje üstünde karışık kullanılabilir; otomatik akış açık projenin
kaldığı yerden devam eder.

Testler:

```bash
cd C:/Users/Ömer/Desktop/vid/video-uretim/tablo_studio && ../MoneyPrinterTurbo/venv/Scripts/python.exe -m pytest tests -q
```

Canlı müze API'lerine çıkan testler için:

```bash
cd C:/Users/Ömer/Desktop/vid/video-uretim/tablo_studio && ../MoneyPrinterTurbo/venv/Scripts/python.exe -m pytest tests -q -m live
```

## Yapılandırma

`config.toml` — yalnızca Tablo Modu ayarları. MPT'nin config'i buradan
okunmaz ve yazılmaz.

| Ayar | Varsayılan | Anlamı |
|---|---|---|
| `mpt.root` | MPT yolu | Boş bırakılırsa otomatik aranır (`MPT_ROOT` ortam değişkeni de kullanılabilir) |
| `search.providers` | `["met", "artic"]` | Kullanılacak müze kaynakları |
| `search.min_width/height` | 1200 | 1080×1920 render için alt sınır |
| `search.min_megapixels` | 2.0 | Kırpma sonrası netlik güvencesi |
| `search.max_aspect_ratio` | 3.0 | Panorama eserler 9:16'ya sığmaz |
| `search.cache_ttl_hours` | 168 | API cevaplarının disk cache süresi |

## Proje klasör düzeni

```
storage/tablo_projects/<slug>/
    project.json                    # aşama durumu, seçilen eser
    artwork/license.json            # lisans kanıtı (seçim anında yazılır)
    research/candidates.json        # tüm adaylar + puan dökümü
    research/sources.json           # toplanan kaynaklar (makine okur)
    research/facts.json             # doğrulanmış bilgiler
    research/research_notes.md      # insan okunur araştırma özeti
    storyboard/storyboard.json      # sahne sahne senaryo + kadrajlar
    storyboard/script.txt           # düz metin anlatım
    storyboard/regions.json         # bulunan görsel bölgeler
    artwork/original.jpg            # indirilen yüksek çözünürlüklü tablo
    artwork/preview.jpg             # arayüz önizlemesi
    artwork/vision.jpg              # görme modeline gönderilen sürüm
    artwork/previews/               # region_map.jpg + sahne kadraj önizlemeleri
    audio/scene_001.mp3             # sahne bazlı MPT TTS çıktıları
    audio/narration.mp3             # sahne seslerinin birleşimi
    audio/timeline.json             # gerçek ses süreleri ve dosya manifesti
    subtitles/subtitles.srt         # sahne sürelerinden üretilen altyazı
    scenes/scene_001.mp4            # kamera hareketli sessiz sahne videoları
    output/combined.mp4             # sahnelerin birleşik sessiz tablo videosu
    output/final.mp4                # narration + altyazı eklenmiş final MP4
    output/render_manifest.json     # render manifesti
    logs/
```

Her pahalı adımın çıktısı **anında diske** yazılır. Streamlit yeniden başlasa
veya bir aşama hata verse bile önceki aşamalar kaybolmaz.

## Araştırma ve senaryo (Aşama 2)

**Araştırma katmanında LLM bilgi ÜRETMEZ.** Önce gerçek kaynaklardan bir paket
toplanır; LLM yalnızca bu paketi Türkçeye çevirip sınıflandırır. Ürettiği
her `fact`, toplanan kaynak kimliklerine karşı denetlenir — uydurma kaynak
kimliği kullanan bilgiler senaryoya giremez.

**Senaryo katmanı ise hikâye anlatır.** Amaç kuru bilgi aktarmak değil,
izleyiciyi tutmak: izleyiciye "siz" diye seslenen, somut ve duyusal, gerilim
kuran bir anlatım. Efsaneler, rivayetler, mitoloji ve dönem dedikoduları
serbesttir — anlatıyı güçlendiriyorsa kullanılır.

Bilgi türleri birbirinden ayrılır; ayrım kaybolmaz, çünkü `storyboard.json`'a
bakan biri neyin belgeli neyin rivayet olduğunu görebilmeli:

| Tür | Anlamı | Kaynak zorunluluğu |
|---|---|---|
| `fact` | Kaynakta açıkça yazan, doğrulanabilir bilgi | **Zorunlu** |
| `visual_observation` | Tabloda gerçekten görülen unsur | Gerekmez (`region_id` yeterli) |
| `interpretation` | Sembolik/amaçsal yorum | Gerekmez, ama `high` güven verilemez |
| `legend` | Efsane, rivayet, mit, dönem dedikodusu | Gerekmez — **ama yumuşatılmalı** |

`legend` sahnelerinde metinde "Rivayete göre", "Anlatılanlara göre", "Söylenir
ki" gibi bir ifade aranır ([`LEGEND_MARKERS`](tablo/research_models.py)). Yoksa
uyarı verilir. Bu bir sansür değil anlatım tercihi: rivayeti rivayet olarak
söylemek düz iddiadan zaten daha etkileyici, ve uydurma belgelenmiş gerçek
kılığına girmiyor.

Tartışmalı bilgiler `disputed: true` işaretlenir ve metin "Yaygın inanışa göre"
gibi bir ifadeyle başlamak zorundadır; başlamıyorsa bilgi elenir.

**LLM sağlayıcısı:** MoneyPrinterTurbo'da hangi sağlayıcı ayarlıysa o kullanılır
(`config.toml` → `[app] llm_provider`). Yeni bir ücretli servis eklenmez.

Ton farkı somut olarak şöyle (aynı tablo, aynı kaynaklar, yalnızca prompt
değişti — El Greco, *The Feast in the House of Simon*):

| | Anlatım |
|---|---|
| Önce | "El Greco, 1608-1614 yıllarında bu sahneyi atölyesiyle tuvale taşıdı." |
| Sonra | "Bu ziyafette bir davetsiz misafir var." → "Masadaki ekmek daha kesilmemiş. Kimse yemeğe başlamamış. Ziyafet durmuş, çünkü esas mesele masada değil, masanın altında." |
| Rivayet | "Ve işte o kadın. **Rivayete göre** Mecdelli Meryem, ama ismi İncil'de geçmez." |

Storyboard doğrulama kuralları ([validators.py](tablo/script/validators.py)):
7-12 sahne, ardışık sıra numaraları, tekrar eden anlatım yok, kaynaksız
tarihsel iddia yok, bilinmeyen kaynak kimliği yok, süre hedefe ±%35 içinde,
açılış kancası kısa.

## Görsel bölgeler ve kadraj (Aşama 3)

Yerel Ollama görme modeli (`qwen2.5vl:7b`) tabloya bakıp anlatılabilir
bölgeleri normalize bbox olarak döndürür. Her sahne bir bölgeyle eşleşir ve
o bölge etrafında 9:16 kamera kadrajı hesaplanır.

**Ollama yoksa uygulama çökmez.** Üç katman:

1. `ollama` — görme modeli gerçekten tabloya bakar
2. `heuristic` — kompozisyon ızgarası; kamera makul yerlere bakar
3. `manual` — kadrajı arayüzden kendiniz seçersiniz

**Bölge etiketleri bilinçli olarak İNGİLİZCE istenir:** qwen2.5vl'nin Türkçe
üretimi bozuk çıkıyor ("yüzlerinin yok olan adam") ve talimat takibi
İngilizcede belirgin şekilde daha iyi (Wtewael testinde 3-4 kullanılabilir
bölgeden 8'e çıktı, konum bazlı benzersiz etiketlerle). Arayüzdeki Türkçe
etiketler sahne eşleştirme sırasında MPT LLM'inden gelir.

**Sahne ↔ bölge eşleştirme LLM ile anlamsaldır.** Kelime örtüşmesi yapısal
olarak yetersizdi: "Jüpiter yıldırım fırlatıyor" ile "flying god hurling a
thunderbolt" ortak kelime paylaşmaz (9 sahnenin 6'sı eşleşemiyordu). Tek
DeepSeek çağrısı hem eşleştirmeyi hem Türkçe etiketleri üretir; LLM yoksa
kelime örtüşmesi yedek olarak devrededir. Doğrulama koşusunda 9/9 sahne
uyarısız eşleşti (örn. "sağda miğferli Minerva" sahnesi, haritada Minerva'yı
gerçekten içeren sağ-üst bölgeye bağlandı).

Kod tarafında uygulanan bbox denetimleri: negatif koordinat düzeltme, görsel
dışına taşma kırpma, çok küçük bölgeyi genişletme, 0.07'den ince şeritleri ve
6:1'den uzun bölgeleri eleme, tekrarlanan etiketleri ve çakışan bölgeleri
eleme, 0-1000 ölçeğindeki koordinatları normalize etme.

**Kadraj matematiği kritik nokta:** 9:16 oranı normalize uzayda değil **piksel
uzayında** hesaplanır. `x/width` görsel genişliğine, `y/height` yüksekliğine
göre normalize olduğu için kare olmayan tablolarda `width == height * 9/16`
yazmak yanlış kadraj üretir.

### Model kalitesi hakkında dürüst not

`qwen2.5vl:7b` 6 GB VRAM'de çalışır ama **bölge tespiti mükemmel değildir**.
İngilizce prompt'a geçtikten sonra figür yoğun Wtewael tablosunda 8 gerçek,
benzersiz ve konum bazlı etiketli bölge üretti (yedek gerekmedi); puslu Turner
deniz manzarası gibi az figürlü eserlerde ise hâlâ halüsinasyon görülebilir.
Etiket-bbox kayması da olabilir (örn. "mavi zırhlı adam" kutusu figürün biraz
sağına oturdu). Kadrajları 8. adımdan gözden geçirip elle düzeltmek her zaman
mümkündür.

Süreler bu donanımda: bölge tespiti **~3 dk** (model kısmen CPU'ya taşıyor),
LLM eşleştirme **~1 dk**.

## Aşama 1'de öğrenilen API tuzakları

Bunlar canlı API çağrılarıyla doğrulandı; kodda ilgili yerlerde de not düşüldü.

| Tuzak | Sonuç | Çözüm |
|---|---|---|
| **Met: `q` en sonda olmalı** | `q` başta olduğunda Met sorguyu **tamamen yok sayıp** aynı jenerik listeyi döndürüyor ("gladiator" ve "shipwreck" aynı 37 sonucu veriyordu) | `build_search_params()` `q`'yu her zaman son ekler; `test_met_query_param_must_be_last` bunu korur |
| **Met: `isPublicDomain=true` güvenilir değil** | Filtreye rağmen telifli eser dönebiliyor (örn. `objectID 36225`) | Lisans, eser cevabından yeniden doğrulanır; telifli olanlar elenir ve görsel ölçümüne çıkılmaz |
| **Met: çok kelimeli sorgu = AND** | "gladiator arena" 0 sonuç, "gladiator" 331 sonuç | Kademeli arama: tam sorgu → malzeme filtresiz → tek tek kelimeler |
| **Met: boyut vermiyor** | Çözünürlük filtresi uygulanamıyor | Görselin ilk baytları akış hâlinde okunup PIL ile ölçülür (~8-24 KB yeterli) |
| **Met: bazı objectID'ler 404** | Hata listesi kirleniyordu | 404 ayrı `NotFoundError`; sessizce atlanır, `not_found` sayacına yazılır |
| **Met: görsel sunucusu 406** | `Accept: application/json` session geneline konduğunda görsel indirilemiyor | `Accept` istek başına ayarlanır |
| **ARTIC: IIIF `AIC-User-Agent` zorunlu** | Bu başlık olmadan görsel indirmede **her boyut 403** döner; tarayıcı User-Agent'ı da kurtarmaz. (Aşama 1'de bunu "keyfi genişlikler yasak" diye yanlış teşhis etmiştim; asıl sebep eksik başlıkmış.) | Başlık `http_utils` oturumunda varsayılan gönderiliyor |
| **ARTIC: `classification_title` yetersiz** | "mezzotint", "etching" gibi baskılar tablo sanılıyordu | `artwork_type_title == "Painting"` ile filtrelenir |
| **`requests.Session` thread-safe değil** | Paralel görsel ölçümü rastgele başarısız oluyordu | Her iş parçacığına kendi session'ı verilir |
| **Wikipedia: tam ressam adı aramayı öldürüyor** | "…Joseph Mallord William Turner" eseri hiç bulamıyordu, tek kaynakla kalınıyordu | Genişten dara: önce yalnız başlık, sonra başlık+soyadı |
| **Aksanlı harfler kelime bölüyordu** | `[^a-z0-9]` normalizasyonu "Gérôme"u "g r me" yapıp benzerliği 0.67'den 0.40'a düşürüyordu | Unicode farkındalıklı `[\W_]+` |
| **Ollama cevabı yarıda kesiliyordu** | Varsayılan çıktı sınırı 12 bölgelik JSON'u ortasında kesiyor, sağlam bölgeler de çöpe gidiyordu | `num_predict=3072`, `num_ctx=8192` + kesilen cevaptan tamamlanmış bölgeleri kurtarma |
| **Kayan nokta 1.0'ı aşıyordu** | Kadraj görselin tamamını kapladığında `height=1.0000000000000002` üretilip doğrulama patlıyordu | Son değerler sınırlara oturtuluyor |
| **Düşük sıcaklık tekrar döngüsü** | `temperature=0.2` modeli aynı etiketi üç kez yazmaya itiyordu | 0.45 + prompt'ta açık "etiketler farklı olsun" kuralı + kod tarafında etiket tekrarı eleme |
| **Görme modeli prompt örneğini kopyalıyordu** | Somut örnek verilince model tabloya bakmadan örnekteki etiket/koordinatları birebir yapıştırdı; sayısız yer tutucu verilince de ölçeği kaybetti (hepsi 0.02×0.02) | Başka bir resme ait iki somut örnek + kopya tespiti (örnek bbox/etiket birebir dönerse bölge reddedilir) |
| **Taşan koordinat yanlış ölçeklendi** | `x=1.206` "0-100 ölçeği" sanılıp 100'e bölünüyor, bölge 0.012'ye inip yok oluyordu | ≤2.0 değerler taşmış normalize sayılıp sınırlara oturtulur; yalnızca >2.0 yeniden ölçeklenir |
| **Etiket tekrarı bölgeleri eritiyordu** | "uçan adam" 4 farklı figür için kullanılınca 12 bölgenin 8'i atılıyordu | Yakın konumdaki tekrar = kopya (elenir); uzak konumdaki tekrar = farklı figür (yeniden adlandırılır) |
| **Yedek bölge id çakışması** | `len+1` mantığı ikinci bir `region_05` üretiyor, `RegionSet.get` yanlış bölge döndürüyordu | Boş numaradan devam eden id üretimi |
| **Sahne eşleştirme 6/9 başarısız** | Türkçe anlatım ↔ bölge etiketi kelime örtüşmesi yapısal olarak imkânsızdı | LLM anlamsal eşleştirme (birincil) + kelime örtüşmesi (yedek); 9/9 uyarısız |
| **TTS süresi sahne başına ~0.9 sn eksik ölçülüyordu** | `get_audio_duration(sub_maker)` KONUŞMANIN bittiği anı verir, mp3 dosyasının uzunluğunu değil. 9 sahnede 7.9 sn birikiyor, video sesten kısa kalıyor, `-shortest` son iki sahnenin anlatımını **tamamen kesiyordu**; altyazılar giderek öne kayıyordu | Süre önce DOSYADAN ölçülür (`get_audio_duration(str(path))`), sub_maker yalnızca yedek. Ölçülen sapma: +7.929 sn → 0.000 sn |
| **Sahne arası sessizlik videoda yoktu** | narration.mp3'te sahne aralarında 0.15 sn sessizlik var, sahne videoları yalnızca kendi ses uzunluğu kadardı; fark her sahnede birikiyordu | `scene_render_durations()` sahne videosunu bir sonraki sahnenin başlangıcına kadar uzatır |
| **Boşluk uzunluğu tahmin ediliyordu** | mp3 kare boyutu + encoder dolgusu yüzünden istenen 0.15 sn gerçekte 0.147 sn çıkıyor; 8 boşlukta ~0.25 sn kayma | Boşluk üretilen narration.mp3'ten türetilir: `(toplam − konuşma) / (sahne−1)`. Sonuç: görüntü-ses farkı −8.85 sn → −0.01 sn |
| **`completed` aşaması hiç işaretlenmiyordu** | Final video üretilse de proje `scenes_rendered`da kalıyor, manifest diskte olmayan dosyayı "üretildi" diye yazıyordu | Final video varlığı doğrulanır; varsa `completed`, yoksa manifestte boş bırakılır |
| **Bitmiş proje arayüzde açılamıyordu** | `candidates.json` / `facts.json` / `regions.json` yoksa akış "henüz arama yapılmadı"da tıkanıyor, kayıtlı senaryo ve video erişilemez oluyordu | Her kademe eksik dosyada bir alt kademeye devrediyor: seçili eser → senaryo → kayıtlı kadraj → ses → video |
| **Ses dili anlatım diline bakmıyordu** | İngilizce senaryolu proje `tr-TR-AhmetNeural` ile okunuyordu | Ses listesi `storyboard.language`'a göre süzülür (`tr`→`tr-TR`, `en`→`en-US`); "tüm diller" kutusu kaçış yolu |
| **`auto_topics` config'den okunmuyordu** | Ayar `[search]` içinde ama kod yalnızca kök seviyeye bakıyordu; kullanıcının listesi sessizce yok sayılıyordu | Her iki konum da okunur |
| **Elle yazılan voice adı** | MPT'de olmayan bir ad yazılınca TTS sessizce düşüyordu | MPT'nin kendi ses listesinden seçim (`get_all_azure_voices`) |
| **Render preview.jpg'den yapılabiliyordu** | 900 px önizleme 1080×1920'ye büyütülünce görüntü bulanıklaşıyordu | Orijinal yoksa yeniden indirilir; render daima orijinal çözünürlükten |
| **Altyazı karenin ortasında, yüzün üstünde** | SRT çözünürlük taşımaz; libass 384×288 sanal tuval varsayıp her şeyi 6.67 kat büyütüyor: `FontSize=14` ekranda ~93 px, `MarginV=160` alttan ~1066 px (yani orta) oluyordu. Filtreye `original_size` vermek de çözmedi | Altyazı, `PlayResX/PlayResY` açıkça yazılmış bir ASS dosyasına çevrilip `ass` filtresiyle basılır; ölçüler gerçek piksel |
| **ASS metninin başına virgül sızıyordu** | `Format:` satırında standart `Name` alanı unutulunca alanlar kayıyor, ekranda `,Two thousand years…` görünüyordu | Format satırı 10 alanlı standart hâline getirildi; test alan sayısını kilitliyor |
| **Çok dilli sesler listede görünmüyordu** | `MultilingualNeural` serisi `en-US`/`de-DE` önekli olduğu için dil süzgecine takılıyordu; geriye yalnızca iki tek dilli Türkçe ses kalıyor, tını robotik duyuluyordu | Süzgeç çok dilli sesleri her zaman geçiriyor ve başa alıyor |
| **`-V2-` sesler sessizce düşüyordu** | Bu sesler Azure Speech anahtarı ister; anahtar yokken seçilebiliyordu | Anahtar yoksa listeden çıkarılır |
| **Senaryo değişince eski ses kullanılıyordu** | Otomatik akış yalnızca "narration.mp3 var mı" diye bakıyordu; senaryo yeniden üretilince videoya ESKİ anlatım gidiyordu | `_audio_is_stale()` sahne kimliklerini ve süre alanlarını karşılaştırıyor |

## İlk yayınlanan videodan çıkan dört düzeltme

Turner videosu (2026-08-04) yayınlandıktan sonra dört kusur tespit edildi ve
dördü de kaynağında düzeltildi.

| Kusur | Kök neden | Çözüm | Ölçüm |
|---|---|---|---|
| **Altyazı ekranı kaplıyordu** | Sahne başına TEK SRT bloğu; 12 sn'lik sahne 5-6 satır olarak duruyordu. `_wrap_caption` iki satıra kırpıyor ama taşan metni tek uzun satır bırakıyordu | Cümle → cümle içi → kelime kademesinde bölme; süre karakter sayısıyla dağıtılır; dengeli sarma yetim parça bırakmaz | 4 projede 3+ satırlı blok **0**, en kısa cue 0.83 sn |
| **Kamera hareket etmiyordu** | `crop_for_bbox` kadrajı görsel sınırına oturtuyor; yatay tabloda 9:16 zaten en geniş görünüm olduğu için `zoom=1.35` hiçbir şey yapmıyordu | Yakın plan bbox'tan değil, geniş kadrajın ölçeklenmesinden üretilir (`scale_crop`) — bbox'ı içerme zorunluluğu yok | Turner'da 9 sahnenin 6'sı hareketsizdi → **0** |
| **Kadraj yanlış yere bakıyordu** | Görme modelinden **0-1 ondalık** koordinat isteniyordu; qwen2.5vl bu ölçekte grounding yapmıyor, kutuları sol kenara yığıyordu | Prompt 0-1000 tamsayı ızgarasına çevrildi + "sağdaki özne x>500" kuralı | Vasari'de 7 bölgenin 5'i yanlış yerdeydi → 8 bölgenin tamamı doğru yerde |
| **Senaryo robotik ve kuruydu** | Araştırma katmanı LLM'e künye bilgisi veriyordu ("1922'de müze satın aldı"); puanlama olay bildiren terimlerle mesaj taşıyan terimleri aynı saymıştı | Künye bilgileri prompt'a hiç girmiyor (`PROVENANCE_MARKERS`); `MESSAGE_KEYWORDS` iki kat ağırlık; insansız manzaraya −16 ceza; `auto_topics` mesaj odaklı yenilendi | Turner ilk sıradan düştü; Vasari senaryosunda künye cümlesi yok |

Ayrıca: yedek bölge listesindeki **tüm tabloyu kaplayan** "genel görünüm"
kutusu kaldırıldı ve %70'ten fazlasını kaplayan bölgeler eleniyor. O kutu
varken eşleştirici sahnelerin çoğunu oraya bağlıyordu (8 sahnenin 5'i) ve
kamera hiçbir şeye odaklanmıyordu.

## Puanlama

Adaylar 0-100 arası puanlanır. Bileşenler (üst sınırlar):

| Bileşen | Puan | Neye bakar |
|---|---:|---|
| Alaka | 22 | Sorgu terimlerinin eserde geçmesi (başlıkta geçmesi daha değerli) |
| Anlatı zenginliği | 18 | Savaş, tören, mahkeme, mitoloji gibi olay yoğunluğu |
| Çözünürlük | 15 | 12 MP ve üzeri tam puan |
| Çoklu figür | 12 | Kalabalık / grup işaretleri |
| Tarihsel bağlam | 10 | Dönem, uygarlık, tarihsel figür sinyalleri |
| 9:16 kırpma uygunluğu | 8 | Dikey ve kareye yakın eserler avantajlı |
| Bölge potansiyeli | 8 | Etiket çeşitliliği (Aşama 3'te gerçek bölge sayısıyla değişecek) |
| Kayıt kalitesi | 7 | Ressam, tarih, açıklama, etiket zenginliği |
| **Cezalar** | negatif | Sade portre −18, natürmort/etüt −5/adet, alakasız eser −30 |

**Kamu malı olmayan eser her koşulda 0 puan alır ve seçilemez.**

## Aşama 4 — Seslendirme ve timeline

Tablo Modu yeni bir TTS servisi eklemez. `tablo/audio/mpt_voice_adapter.py`,
MoneyPrinterTurbo'nun mevcut `app.services.voice.tts`, `parse_voice_name` ve
`get_audio_duration` fonksiyonlarını kullanır.

**Ses seçimi.** Varsayılan bilerek `tr-TR-*` değil. Microsoft'un
"…MultilingualNeural" serisi Türkçeyi de okuyor ve tonlaması `tr-TR-AhmetNeural`e
göre belirgin şekilde daha doğal — robotik tını asıl oradan geliyordu. Bu sesler
`en-US`/`de-DE` önekiyle listelendiği için dil süzgecine takılıp gizleniyorlardı;
artık süzgeç onları her zaman geçiriyor ve listenin başına koyuyor. Varsayılan
`config.toml` → `[voice] default_voice` ile değişir. Arayüzdeki **🔊 Sesi dinle**
düğmesi seçili sesle senaryonun ilk cümlesini okutur.

`-V2-` sesler Azure Speech anahtarı ister; anahtar yoksa listeden çıkarılır
(yoksa seçilip TTS sessizce düşüyordu).

Her storyboard sahnesi ayrı dosyaya seslendirilir:

```text
audio/scene_001.mp3
audio/scene_002.mp3
...
```

`tablo/audio/timeline_builder.py` her ses dosyasının gerçek süresini storyboard'a
geri yazar (`audio_duration`, `start_time`, `end_time`), sahneler arasına
ayarlanabilir 0-500 ms boşluk koyar, `audio/narration.mp3` ve
`subtitles/subtitles.srt` üretir. Böylece kamera hareketi konuşulan sahneyle
birebir aynı sürede kalır.

## Aşama 5 — Kamera hareketi ve sahne render

`tablo/render/scene_renderer.py`, tek yüksek çözünürlüklü tabloyu kullanarak her
sahneyi 1080×1920 H.264/yuv420p MP4 olarak render eder. Pexels veya rastgele
stok video kullanılmaz. Hareketler `start_crop` → `end_crop` arasında
`ease_in_out` eğrisiyle üretilir; crop oranı bozulmaz.

`tablo/render/video_composer.py`, sahne MP4'lerini sıralı biçimde
`output/combined.mp4` içine birleştirir; `compose_final_video()` narration sesini
ve SRT altyazıyı ekleyerek `output/final.mp4` üretir. Ayrıca `MPTVideoAdapter`,
final ses/altyazı/BGM kompozisyonu için MPT'nin
`app.services.video.generate_video` fonksiyonuna kontrollü köprü sağlar.

## Canlı uçtan uca doğrulama

2026-08-03 doğrulama koşusunda `storage/tablo_projects/e2e-dogrulama-tablo-modu/`
altında gerçek pipeline dosya yapısı üretildi:

- MPT voice adapter gerçek Edge/Azure TTS ile `tr-TR-AhmetNeural-Male` sesini kullandı.
- `audio_real_tts/scene_001.mp3` ... `scene_003.mp3` üretildi.
- `output/final_real_tts.mp4` ffprobe ile doğrulandı:
  - video: H.264, 1080×1920
  - audio: AAC
  - süre: 12.879 sn
  - dosya boyutu: 886590 byte
- Ses seviyesi doğrulandı: `mean_volume: -17.9 dB`, `max_volume: -3.2 dB`.
- Contact sheet boş/siyah değil; 9:16 karelerde tablo üzerinde kamera hareketi ve okunur altyazı görünüyor.

## Aşama 6 — Tam otomatik üretim

`tablo/auto_pipeline.py` içindeki `run_auto_pipeline()`, arayüzdeki 12 adımın
hepsini tek çağrıyla sırayla çalıştırır. Arayüzde **⚡ Tam otomatik üret**
düğmesine karşılık gelir.

Yeni bir üretim mantığı yazmaz; her adımda arayüzün kullandığı fonksiyonun
aynısını çağırır. Böylece elle ilerleyen akışla otomatik akış zamanla
birbirinden ayrışmaz.

İki tasarım kararı:

- **Devam edebilir.** Her adım önce diskteki çıktıya bakar. TTS'te hata alıp
  yeniden çalıştırırsanız arama/araştırma/senaryo yeniden üretilmez — LLM
  parası ikinci kez harcanmaz. `force=True` her şeyi baştan üretir.
- **Streamlit'ten bağımsız.** İlerleme `on_progress(label, detail)` geri
  çağrısıyla bildirilir; aynı fonksiyon arayüzden, betikten ve testten çalışır.

Hata olursa `AutoPipelineError` fırlatılır ve `.step` alanı hangi adımda
kalındığını söyler; arayüz bunu "düzeltip tekrar denerseniz tamamlanan adımlar
korunur" mesajıyla gösterir.

```python
from tablo.auto_pipeline import run_auto_pipeline

result = run_auto_pipeline("peasant wedding", providers=["met", "artic"], duration=45)
print(result.final_video, result.project.stage)
```

## Seslendirmeyi dışarıda yapmak (ElevenLabs akışı)

Edge-TTS'in Türkçe kadrosu iki eski nesil sesten ibaret; "MultilingualNeural"
serisi ise dili cümle cümle tahmin ettiği için Türkçe metni bazen Almanca/
İngilizce fonetiğiyle okuyor. Bu yüzden anlatımı dışarıda üretip pipeline'a geri
vermenin yolu açıldı.

```bash
python -m tablo.cli basla "gladiator arena"
# → çıkan metni ElevenLabs'a yapıştır, mp3'ü indir
python -m tablo.cli bitir <slug> --ses indirilen.mp3
```

`basla` senaryo ve kadrajlara kadar her şeyi üretip durur
(`run_auto_pipeline(stop_after="eslestirme")`), anlatımı sahneler boş satırla
ayrılmış hâlde hem ekrana hem `storyboard/elevenlabs.txt`'e yazar. `bitir` sesi
`audio/narration.mp3` olarak içeri alır, sahne sınırlarını bulur ve videoyu
tamamlar. Diğer komutlar: `metin <slug>`, `liste`.

### Sahne sınırları nasıl bulunuyor

Pipeline sahne başına süre bilmek zorunda (kamera hareketi o süreye kilitli),
ama dışarıdan gelen ses tek dosya. [external_audio.py](tablo/audio/external_audio.py)
bu sınırları bulur. Bu bir konuşma tanıma işi değil — metin zaten elde, yapılan
şey hizalama:

| Yöntem | Nasıl | Ölçülen sapma |
|---|---|---|
| `whisper` | faster-whisper kelime zaman damgaları, bilinen metne difflib ile hizalanır | en kötü **0.21 sn**, ortalama 0.10 |
| `silence` | karakter sayısından tahmin + ffmpeg `silencedetect` ile duraklamaya oturtma | en kötü **1.81 sn**, ortalama 0.39 |

Varsayılan `auto`: önce whisper denenir, kurulu değilse sessizliğe düşülür.
Ölçüm, gerçek TTS sesi olan üç proje üzerinde bilinen sahne süreleriyle
karşılaştırılarak yapıldı (25 sınır). Whisper 74 sn'lik ses için CPU'da ~36 sn
sürüyor — render süresinin yanında ihmal edilebilir.

Sınırlar **bitişiktir**: sahne N'in bittiği an sahne N+1'in başladığı andır.
TTS yolundaki "sahne arası boşluk" hesabı burada yok; boşluk zaten sesin içinde
ve sınır konuşmanın yeniden başladığı ana konduğu için görüntü-ses kayması
yapısal olarak imkânsız.

Bu akışta öğrenilenler:

| Tuzak | Sonuç | Çözüm |
|---|---|---|
| **Sınır duraklamanın ortasına konuyordu** | Her sahne sistematik olarak 0.2-0.5 sn öne kayıyordu, üstelik hata hep aynı yöne | Sınır duraklamanın BİTİŞİ; sahne sınırı sonraki konuşmanın başladığı andır |
| **İki sınır aynı duraklamaya oturabiliyordu** | Sıfır veya negatif süreli sahne | Artan sıra kısıtlı dinamik programlama ile atama |
| **Uzun duraklama tercihi fazla agresifti** | `alpha=1.2` cümle içi uzun nefesleri sahne sonu sanıyor, bir sınırda 4 sn sapma üretiyordu | Parametreler gerçek veri üzerinde taranarak seçildi (`alpha=1.0`, pencere 2.0 sn) |
| **Windows konsolu Türkçe harfleri bozuyordu** | cp1254 çıktısı kopyalanıp ElevenLabs'a yapıştırılacak metni bozuyordu | CLI stdout/stderr'i UTF-8'e çeviriyor |

## Senaryo stoğu — beklemeyi ortadan kaldırmak

`basla` bu donanımda uçtan uca **~30 dk** sürüyor (bölge tespiti ~3 dk, LLM
eşleştirme ~1 dk, geri kalanı araştırma ve senaryo LLM çağrıları). Video
üretilmek istendiği anda bu süre bekleniyordu. [stock.py](tablo/stock.py) bu
süreyi kaldırmıyor — **öne alıyor**: aynı pipeline arka planda önceden koşuyor,
sonuç rafta bekliyor.

```bash
python -m tablo.cli stok-durum              # rafta kaç senaryo var
python -m tablo.cli stok-al                 # metni ver + rezerve et (anında)
python -m tablo.cli bitir <slug> --ses x.mp3
```

Arka plan üretimi Windows Görev Zamanlayıcı'ya bir kere kurulur:

```cmd
kur_zamanlayici.cmd          REM yonetici olarak; 4 saatte bir calisir
kur_zamanlayici.cmd /kaldir
```

Görev [`stok_doldur.cmd`](stok_doldur.cmd) → `stok-doldur --hedef 3 --adet 1`
çağırır ve `storage/logs/stok_YYYYAAGG.log` dosyasına yazar. Stok doluysa
hiçbir şey yapmadan çıkar.

Dört tasarım kararı ve gerekçeleri:

| Karar | Neden |
|---|---|
| Durum `project.json`'da değil, proje klasöründeki `stock.json` sidecar'ında | Stok katmanı kaldırılsa projeler geçerli kalır; mevcut `project.json`'lar migrate edilmez |
| Merkezî index yok, her `survey()` diski tarar | Bir projeyi elle silmek stoktan da düşürür, index bozulmaz |
| `stok-al` rezerve eder | Stok çok tüketicili: arka planda üretim sürerken metin alınabiliyor. İşaret olmadan aynı proje iki kez teslim edilir |
| Koşu başına **tek** senaryo (`--adet 1`) | Üçünü birden üretmek GPU'yu ~90 dk kilitler, o sırada elle video üretmek imkânsızlaşır |

**Hazır olma ölçütü eşleştirmenin bitmesidir**, "storyboard.json var" değil.
Senaryo üretilip bölge eşleştirmesi yapılmamışsa sahnelerin kadrajı yoktur ve
`bitir` render aşamasında patlar. `survey()` bu yüzden sidecar'a değil diske
inanır: sidecar "ready" derken senaryo eksikse kayıt `failed`'a düşer.

Sidecar'sız (elle üretilmiş) projeler sayıma **girmez** — girseydi raf dolu
görünüp zamanlayıcı hiç üretmezdi. `stok-ekle <slug>` ile dahil edilebilirler.
`bitir` başarıyla bitince proje otomatik `consumed` işaretlenir.

Konu ve eser tekrarı için yeni mantık yazılmadı: konu seçimi
`pick_auto_topic()`, eser elemesi `used_artwork_ids()` üzerinden yapılıyor. İki
ayrı eleme mantığı olsaydı biri düzeltilip diğeri unutulurdu.

## Sonraki aşamalar

MD'deki altı aşamanın tamamı bitti. Sıradaki iyileştirme adayları: arka plan
müziği (MPT'nin BGM yolu `MPTVideoAdapter` üzerinden hazır), senaryo dilinin
proje ayarından seçilebilmesi (şu an üretim Türkçe) ve bölge tespitinin seyrek
kompozisyonlu tablolarda güçlendirilmesi.
