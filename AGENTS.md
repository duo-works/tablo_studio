# Tablo Studio — ajanlar için çalışma kuralları

## Temel ilke: MoneyPrinterTurbo'ya dokunma

Bu proje `../MoneyPrinterTurbo` klasöründeki **hiçbir dosyayı değiştirmez**.
MPT bir kütüphane gibi kullanılır: `tablo/mpt_bridge.py` MPT kökünü bulup
`sys.path`'e ekler; ses, LLM ve altyazı servisleri oradan import edilir.

Bir şeyin MPT'de düzeltilmesi gerekiyorsa kod yazma — bulguyu raporla. MPT
güncellendiğinde bu projenin bozulmaması bu kuralın tek amacıdır.

## Ortam

Bu projenin kendi venv'i **yoktur**. MPT'nin venv'i kullanılır:

```bash
cd C:/Users/Ömer/Desktop/vid/video-uretim/tablo_studio && ../MoneyPrinterTurbo/venv/Scripts/python.exe -m pytest tests -q
```

Arayüz 8510 portunda çalışır (`run_webui.cmd`); MPT WebUI 8501'de kalır.

`config.toml` yalnızca Tablo Modu ayarlarını taşır. LLM sağlayıcısı, TTS ve
API anahtarları MPT'nin kendi `config.toml`'undan gelir; oraya yazma.

## Testler

```bash
../MoneyPrinterTurbo/venv/Scripts/python.exe -m pytest tests -q          # tamamı
../MoneyPrinterTurbo/venv/Scripts/python.exe -m pytest tests -q -m live  # canlı müze API'leri
```

`live` işaretli testler gerçek müze API'lerine çıkar ve ağ ister; CI onları
çalıştırmaz.

Davranış değiştiren her düzeltme testle kilitlenir. Bu depodaki testlerin
çoğu bir regresyonun anısıdır: `test_captions.py`, `test_crop_calculator.py`
içindeki "kamera hareketi çöküşü" bölümü ve `test_external_audio.py` gerçek
üretim koşumlarında görülmüş hatalardan doğdu.

## Değişiklik yaparken

- **Ölç, tahmin etme.** Bu projedeki her önemli düzeltme bir ölçümle
  gerekçelendirildi (hizalama sapması, hareketsiz sahne sayısı, yanlış konumlu
  bölge sayısı). Sayı üretemiyorsan değişiklik gerekçesiz demektir.
- **Gerçek projelerle doğrula.** `storage/tablo_projects/` altında geçmiş
  koşumlar duruyor; yeni bir hizalama veya kadraj mantığı bunlara karşı
  sınanabilir. Kullanıcının projelerini DEĞİŞTİRME — kopyala, kopyayı sil.
- **Öğrenilen tuzağı yaz.** `README_TABLO.md` içindeki tuzak tabloları bu
  projenin kurumsal hafızası. Yeni bir tuzak bulursan oraya ekle.
- **Yorumlar nedeni anlatır.** "Ne yaptığı" koddan okunuyor; yorum "neden
  böyle" sorusunu yanıtlamalı ve mümkünse ölçümü içermeli.

## Git

- Doğrudan `main`'e commit atma. DW kimlikli branch aç, PR üzerinden ilerle.
- Gizli bilgi asla commit edilmez. `config.toml`, `client_secret.json`,
  `*_token.json` ve `.env` gitignore'dadır; durumu değiştirme.
- Commit mesajı ne yapıldığını değil **neyin bozuk olduğunu** anlatsın.

## Bilinen sınırlar

- Görme modeli (`qwen2.5vl:7b`, 6 GB VRAM) figür yoğun tablolarda iyi; puslu,
  az figürlü manzaralarda hâlâ halüsinasyon görebilir. Bu yüzden puanlama
  insansız manzaraları eler.
- `ruff` bu kod tabanında henüz temiz değil (ölçüm: 150 `check` hatası, 59
  dosya `format`). CI'da lint işi bu yüzden yok; açılması ayrı bir
  biçimlendirme PR'ı ister.
