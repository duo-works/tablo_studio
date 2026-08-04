# AI Ajanı Konvansiyonları — tablo_studio

Bu dosya Claude Code, Codex ve benzeri ajanların bu repo'da çalışırken uyması gereken kuralları içerir — **ajan kuralları için tek kaynak burasıdır.** `CLAUDE.md` bu dosyaya yönlendirir.

## Bağlam

`duo-works` organizasyonuna ait, iki kişilik bir ekip. **Her iki geliştirici de kendi AI ajanlarıyla çalışıyor.** Görev takibi **Notion**'da, kod review **GitHub PR**'da. GitHub Issues kapalıdır.

Ekip iki hat yürütüyor ve bu repo ikincisidir:

| Hat | Repo | Ne üretir |
|---|---|---|
| Trend / aday tespiti | [`Yt_Automation`](https://github.com/duo-works/Yt_Automation) | Notion'a video adayı |
| **Video üretimi** | **bu repo** + `MoneyPrinterTurbo` | Adaydan final video |

---

## İlk kez buradaysan — okuma sırası

Projenin durumu **repo'da değil, Notion'da** yaşıyor; yalnızca dosyaları okuyarak eksik bir tablo çıkarırsın.

| # | Nereye | Ne öğrenirsin |
|---|---|---|
| 1 | Bu dosyanın tamamı | Kurallar, oturum protokolü, komutlar |
| 2 | [`README_TABLO.md`](README_TABLO.md) | Pipeline ne yapıyor, altı aşama, nasıl çalıştırılır |
| 3 | Notion → [🎬 PRD](https://app.notion.com/p/3a79bfc93b2e813087b6c35c78af0ee7) | Kapsam, **v1'de olmayacaklar**, YPP politika riski |
| 4 | Notion → [📈 Trend Adayları](https://app.notion.com/p/9f4059b1163b4bab92953296cb68b244) | **Bu reponun girdisi** — üretilecek konular |
| 5 | Notion → [📋 Görevler](https://app.notion.com/p/93190546ef3941c88ab1d2bd0d1fface) | Sıradaki iş, DW-ID'ler |
| 6 | Notion → [📓 Oturum Kaydı](https://app.notion.com/p/cb1df32162934baba379c8733813893f) | Kim şu an neye dokunuyor |

Notion bağlantın yoksa 3–6'yı okuyamazsın — **eksik bilgiyle konuştuğunu açıkça söyle**, tahmin etme.

---

## 🔒 Bu repo'nun iki değişmezi

### 1. MoneyPrinterTurbo'ya dokunulmaz

Bu proje MPT klasöründe **hiçbir dosyayı değiştirmez.** MPT bir kütüphane gibi kullanılır: `tablo/mpt_bridge.py` MPT kökünü bulup `sys.path`'e ekler; ses, LLM ve altyazı servisleri oradan import edilir.

Sebebi: MPT upstream (`harry0703/MoneyPrinterTurbo`) güncellenebilmeli ve mevcut YouTube otomasyonu bozulmamalı. MPT içinde bir şey değişmesi gerekiyorsa **adaptör yaz**, kaynağa dokunma.

### 2. Trend Adayları veritabanı bir sözleşmedir

Girdi elle uydurulmaz — `📈 Trend Adayları` tablosundan gelir. Sözleşme: [`Yt_Automation` → ADR-0011](https://github.com/duo-works/Yt_Automation/blob/main/docs/decisions/0011-trend-video-koprusu.md)

**Bu repo hangi alanları yazabilir:**

| Alan | Yazılabilir mi |
|---|---|
| `Durum` — `İnceleniyor` → `Seçildi` → `Üretiliyor` → `Üretildi` → `Yayınlandı` / `Elendi` | ✅ |
| `Video URL`, `Üretim notu` | ✅ |
| `Hız`, `İvme`, `Boşluk skoru`, `Talep`, `Arz`, `Kaynak sayısı`, `Sınıf` … | ❌ **salt okuma** |
| Yeni satır oluşturma | ❌ |

⚠️ Ölçüm alanlarını trend hattı yazar. Bir ajanın "iyileştirme" niyetiyle o alanlara dokunması **kimseye görünmez** ve huninin sıralamasını sessizce bozar.

Video üretilince `Durum`'u ilerletmek zorunludur: aksi halde trend hattı aynı konuyu tekrar aday olarak önerir.

---

## Oturum protokolü (zorunlu)

İki kişinin ajanları birbirinden habersiz çalışırsa aynı dosyaya girer, birbirinin işini tekrar eder veya çelişen kararlar alır. Panzehiri Notion'daki **📓 Oturum Kaydı** database'i.

🔗 https://app.notion.com/p/cb1df32162934baba379c8733813893f

### Oturum BAŞINDA — kod yazmadan önce

`/oturum-basla` komutu bunu yürütür. Özet:

1. **Kimliğini belirle** — `git config user.name`. Ortak Notion hesabı kimin çalıştığını bilmiyor; tek kaynak git'tir. Aksansız yazımlar da geçerli (`Omer Faruk Gulec` = `Ömer Faruk Güleç`).
2. **Aktif kayıtları sorgula** — MCP yoksa yedek yol: `python3 scripts/oturum-sorgula.py`
3. **🚦 Kanaryayı doğrula** — sonuçta `Tür = Kanarya` satırı yoksa kanal bozuktur; boş sonucun *"kimse çalışmıyor"* mu *"göremiyorum"* mu olduğu ayırt edilemez.
4. **Çakışma kontrolü** — dönen kayıtların `Dokunulan alanlar` değerini kendi dokunacağın dosyalarla karşılaştır.
5. **Kendi kaydını aç.**

⚠️ Sorgu **hata verirse durma noktası burasıdır.** Hatayı "aktif kayıt yok" diye yorumlama — protokolün tüm güvencesi o sorguda.

### Oturum SIRASINDA — kapsam büyürse

`Dokunulan alanlar`da yazmayan bir dosyaya ilk kez dokunmadan önce alanı güncelle ve çakışma sorgusunu tekrarla. Gerçek çakışmaların çoğu oturum ortasında doğar: iş büyür, ortak bir dosyaya uzanırsın, ama kaydın hâlâ eski kapsamı gösterir.

### Oturum SONUNDA

`/oturum-kapat` — ne yapıldı, sıradaki adım, `Durum` (`Tamamlandı` / `Devredildi` / `Bloke`), PR linki.

### Asla

- Kayıt açmadan çoklu-ajan işine başlama
- Başkasının aktif kaydındaki dosyalara dokunma
- Kaydı açık bırakıp gitme — devrediyorsan `/devir`

---

## Komutlar

Gövdeleri `docs/ajan/komutlar/` altında **tek kaynakta** durur; `.claude/commands/` altındakiler oraya yönlendiren ince sarmalayıcılardır.

| Komut | Ne yapar |
|---|---|
| `/oturum-basla` | Çakışma sorgusu → devir notları → kendi kaydını aç |
| `/oturum-kapat` | Ne yapıldı + sıradaki adım + `Tamamlandı` |
| `/gorev DW-42` | Görevi üstlen → branch aç → oturum kaydını başlat |
| `/pr-ac` | PR aç, Notion görev ve oturum kaydını senkronla |
| `/devir` | Yarım kalan işi devret |
| `/soguk-baslangic` | Projeyi sıfırdan öğren, **kaynaklı** özet üret |
| `/denetle` | Bir soğuk başlangıç özetini kaynaklara karşı denetle |

### İlk kurulum

```bash
python3 scripts/ajan-kurulum.py --kur     # kur + doğrula
python3 scripts/ajan-kurulum.py           # yalnızca doğrula
```

Saf Python; Windows'ta da aynı komut (Git Bash gerekmez). Çıkış kodu 0 değilse komutlar güvenilir çalışmaz.

**Codex kullanıyorsan** repo bazında slash komut desteği yok; betik dosyaları `~/.codex/prompts/` altına kopyalar ve **bayat olup olmadıklarını** karşılaştırır.

Betiğin doğrulayamadığı tek şey hook onayı: Claude Code proje hook'ları için bir kez izin ister. Yeni oturumda protokol hatırlatması gelmiyorsa `/hooks` menüsünü bir kez aç.

`NOTION_TOKEN` gerekiyor — `.env.example`'a bak.

---

## Kesin kurallar

1. **`main`'e doğrudan commit veya push yapma.** Her zaman branch aç.
2. **Branch adı:** `<tür>/DW-<numara>-<kisa-aciklama>` — Notion görev ID'si zorunlu. Kullanıcı ID vermediyse sor, uydurma.
3. **Commit mesajı:** Conventional Commits, açıklama Türkçe, gövdede `Notion: DW-<numara>` satırı.
4. **PR başlığı:** `<tür>(<kapsam>): <açıklama> [DW-<numara>]`
5. **Repo köküne plan/rapor/analiz dosyası yazma.** Uzun form dokümantasyon Notion'a gider.
6. **Sır yazma.** `.env` dosyasına dokunma; yeni değişken gerekiyorsa `.env.example`'a değersiz olarak ekle.
7. **Kalıcı mimari karar alındığında** ADR yaz. Bu repo `Yt_Automation`'ın ADR numaralandırmasını paylaşmaz; kendi `docs/decisions/` dizinini kullanır.
8. **MPT'ye dokunma** — yukarıdaki birinci değişmez.

## Kod tarzı

- Çevredeki kodun stiline uy: isimlendirme, yorum yoğunluğu, dosya düzeni.
- Yeni bağımlılık eklemeden önce mevcutlarla çözülüp çözülmediğine bak — MPT'nin venv'i paylaşılıyor.
- Kullanıcı istemediği sürece kapsamı genişletme.
- Testler `pytest tests -q`; canlı müze API'lerine çıkanlar `-m live` ile işaretli ve varsayılan koşumda **atlanmalı**.

## Commit ve push

- Kullanıcı açıkça istemedikçe commit veya push yapma.
- Commit yapılacaksa önce `git status` ve `git diff` ile ne değiştiğini doğrula.
