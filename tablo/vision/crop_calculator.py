"""Kadraj hesabı: bbox -> 9:16 dikey crop.

MD şartları:
- Negatif koordinata izin verme.
- Görsel dışına taşmaya izin verme.
- Çok küçük alanları genişlet.
- 9:16 kadraja göre crop alanını genişlet.
- Önemli unsurun kadraj dışında kalmamasını sağla.
- Orijinal görsel oranını bozma.

DİKKAT — normalize koordinat tuzağı: x/width görsel GENİŞLİĞİNE, y/height
görsel YÜKSEKLİĞİNE göre normalize edilmiştir. Bu yüzden "9:16 oran" kontrolü
normalize uzayda değil, PİKSEL uzayında yapılmalıdır. Kare olmayan bir
tabloda `width == height * 9/16` yazmak yanlış kadraj üretir.
"""

from __future__ import annotations

from tablo.research_models import Crop
from tablo.vision_models import BBox

# Dikey video hedefi.
TARGET_ASPECT = 9 / 16  # genişlik / yükseklik (piksel uzayında)

# Kadraj, ilgi alanının çevresinden bu oranda nefes payı bırakır.
DEFAULT_PADDING = 0.18

# Bir bölge görselin bu kesrinden küçükse aşırı yakınlaşma olur; genişletilir.
MIN_REGION_AREA = 0.02

# Kırpma sonrası kalan alan bu orandan küçükse görüntü fazla büyütülür ve
# render'da bulanıklaşır.
MIN_CROP_WIDTH = 0.12

# Başlangıç ve bitiş kadrajı arasındaki en az ölçek farkı. Bunun altında hareket
# ekranda fark edilmiyor ve sahne statik görünüyor.
MIN_ZOOM_RATIO = 1.06


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def ease_in_out(t: float) -> float:
    """Sinematik hız eğrisi (cubic ease-in-out). 0..1 -> 0..1.

    Kamera hareketinin başında ve sonunda yumuşama sağlar; doğrusal hareket
    ani sıçrama hissi veriyor.
    """
    t = clamp(t)
    if t < 0.5:
        return 4 * t * t * t
    return 1 - pow(-2 * t + 2, 3) / 2


def sanitize_bbox(bbox: BBox) -> tuple[BBox, list[str]]:
    """bbox'ı görsel sınırlarına oturtur. (düzeltilmiş bbox, yapılan düzeltmeler)"""
    notes: list[str] = []

    x, y = bbox.x, bbox.y
    width, height = bbox.width, bbox.height

    if x < 0 or y < 0:
        notes.append("negatif koordinat sıfıra çekildi")
        x, y = max(0.0, x), max(0.0, y)

    if x + width > 1.0:
        notes.append("genişlik görsel dışına taşıyordu, kısaltıldı")
        width = max(0.01, 1.0 - x)
    if y + height > 1.0:
        notes.append("yükseklik görsel dışına taşıyordu, kısaltıldı")
        height = max(0.01, 1.0 - y)

    if width * height < MIN_REGION_AREA:
        notes.append("bölge çok küçüktü, genişletildi")
        scale = (MIN_REGION_AREA / max(width * height, 1e-6)) ** 0.5
        center_x, center_y = x + width / 2, y + height / 2
        width = min(1.0, width * scale)
        height = min(1.0, height * scale)
        x = clamp(center_x - width / 2, 0.0, 1.0 - width)
        y = clamp(center_y - height / 2, 0.0, 1.0 - height)

    return BBox(x=x, y=y, width=width, height=height), notes


def crop_for_bbox(
    bbox: BBox,
    image_width: int,
    image_height: int,
    padding: float = DEFAULT_PADDING,
    zoom: float = 1.0,
) -> Crop:
    """bbox'ı içine alan 9:16 kadraj üretir.

    zoom > 1 kadrajı genişletir (uzaklaşma), zoom < 1 daraltır (yakınlaşma).
    Kadraj her zaman görsel sınırları içinde kalır ve oranı bozulmaz.
    """
    if image_width <= 0 or image_height <= 0:
        raise ValueError("Görsel boyutları pozitif olmalı")

    safe, _ = sanitize_bbox(bbox)

    # Piksel uzayına geç: 9:16 oranı burada anlamlı.
    box_w_px = safe.width * image_width
    box_h_px = safe.height * image_height

    # Nefes payı.
    box_w_px *= 1 + padding * 2
    box_h_px *= 1 + padding * 2

    # bbox'ı tamamen içine alan en küçük 9:16 dikdörtgen.
    crop_h_px = max(box_h_px, box_w_px / TARGET_ASPECT)
    crop_w_px = crop_h_px * TARGET_ASPECT

    crop_w_px *= zoom
    crop_h_px *= zoom

    # Görselden büyük olamaz; oranı korumak için ikisi birlikte küçültülür.
    shrink = min(image_width / crop_w_px, image_height / crop_h_px, 1.0)
    crop_w_px *= shrink
    crop_h_px *= shrink

    # bbox merkezine hizala, sonra sınırların içine it.
    center_x_px = (safe.x + safe.width / 2) * image_width
    center_y_px = (safe.y + safe.height / 2) * image_height

    left = clamp(center_x_px - crop_w_px / 2, 0.0, image_width - crop_w_px)
    top = clamp(center_y_px - crop_h_px / 2, 0.0, image_height - crop_h_px)

    # Kayan nokta hatası 1.0'ı bir tık aşabiliyor (örn. 1.0000000000000002) ve
    # Crop doğrulaması bunu reddediyor. Kadraj görselin tamamını kapladığında
    # gerçekten oluyor, bu yüzden son değerler sınırlara oturtulur.
    width = min(crop_w_px / image_width, 1.0)
    height = min(crop_h_px / image_height, 1.0)
    return Crop(
        x=clamp(left / image_width, 0.0, 1.0 - width),
        y=clamp(top / image_height, 0.0, 1.0 - height),
        width=width,
        height=height,
    )


def crop_aspect_ratio(crop: Crop, image_width: int, image_height: int) -> float:
    """Kadrajın piksel uzayındaki en-boy oranı."""
    return (crop.width * image_width) / (crop.height * image_height)


def crop_contains_bbox(crop: Crop, bbox: BBox, tolerance: float = 0.02) -> bool:
    """Önemli unsur kadraj dışında kalmış mı?"""
    return (
        crop.x <= bbox.x + tolerance
        and crop.y <= bbox.y + tolerance
        and crop.x + crop.width >= bbox.x + bbox.width - tolerance
        and crop.y + crop.height >= bbox.y + bbox.height - tolerance
    )


def scale_crop(
    crop: Crop,
    image_width: int,
    image_height: int,
    scale: float,
    focus: tuple[float, float],
) -> Crop:
    """Kadrajı `focus` noktası etrafında ölçekler. Oran ve sınırlar korunur.

    `crop_for_bbox`ten farkı: bbox'ı İÇERMEK zorunda değildir. Yakın plan tam
    olarak budur — kamera konuya girer, her şeyi kadrajda tutmaz.
    """
    width_px = crop.width * image_width * scale
    height_px = crop.height * image_height * scale
    shrink = min(image_width / width_px, image_height / height_px, 1.0)
    width_px *= shrink
    height_px *= shrink

    center_x_px = clamp(focus[0]) * image_width
    center_y_px = clamp(focus[1]) * image_height
    left = clamp(center_x_px - width_px / 2, 0.0, image_width - width_px)
    top = clamp(center_y_px - height_px / 2, 0.0, image_height - height_px)

    width = min(width_px / image_width, 1.0)
    height = min(height_px / image_height, 1.0)
    return Crop(
        x=clamp(left / image_width, 0.0, 1.0 - width),
        y=clamp(top / image_height, 0.0, 1.0 - height),
        width=width,
        height=height,
    )


def _zoom_pair(
    bbox: BBox, image_width: int, image_height: int, factor: float
) -> tuple[Crop, Crop]:
    """(geniş, dar) kadraj çifti — aralarında GÖRÜNÜR ölçek farkı garanti eder.

    Eski kod dar kadrajı `crop_for_bbox` ile üretiyordu; o fonksiyon bbox'ı
    tamamen içermek zorunda olduğu için geniş bir bölgede daralamıyordu. Yatay
    bir tabloda 9:16 kadraj zaten mümkün olan en geniş görünümdür, dolayısıyla
    geniş ve dar kadraj birebir aynı çıkıyor, zoom sessizce statiğe dönüşüyordu.
    (3000x2318'lik Turner'da 9 sahnenin 6'sında kamera hiç hareket etmedi.)

    Çözüm: dar kadraj bbox'tan değil, geniş kadrajın ölçeklenmesinden üretilir.
    Böylece ölçek farkı `factor` kadar olur — bölgenin boyutundan bağımsız.
    """
    wide = crop_for_bbox(bbox, image_width, image_height, zoom=factor)
    safe, _ = sanitize_bbox(bbox)
    focus = (safe.x + safe.width / 2, safe.y + safe.height / 2)
    tight = scale_crop(wide, image_width, image_height, 1.0 / factor, focus)
    if tight.width < MIN_CROP_WIDTH:
        # Fazla yakınlaşma render'da bulanıklaşır; bu sahnede statik kalmak yeğdir.
        return wide, wide
    return wide, tight


def build_motion_crops(
    bbox: BBox,
    image_width: int,
    image_height: int,
    motion: str = "start_crop_to_end_crop",
) -> tuple[Crop, Crop]:
    """Kamera hareketi için (başlangıç, bitiş) kadrajı üretir.

    Tüm hareketler aynı bbox etrafında kurulur; böylece anlatılan unsur
    hareket boyunca kadrajda kalır.
    """
    base = crop_for_bbox(bbox, image_width, image_height)

    if motion == "static":
        return base, base

    if motion in ("pan_left", "pan_right", "pan_up", "pan_down"):
        start, end = _pan_crops(base, motion, image_width, image_height)
        # Kadraj görselin tamamını kaplıyorsa kayacak yer yok; kaydırma da
        # sessizce statiğe dönüşüyordu. Böyle bir sahnede hiç değilse yakınlaş.
        if _crops_equal(start, end):
            return _zoom_pair(bbox, image_width, image_height, 1.18)
        return start, end

    if motion == "zoom_in":
        return _zoom_pair(bbox, image_width, image_height, 1.35)
    if motion == "zoom_out":
        wide, tight = _zoom_pair(bbox, image_width, image_height, 1.35)
        return tight, wide
    if motion == "subtle_ken_burns":
        return _zoom_pair(bbox, image_width, image_height, 1.12)

    # start_crop_to_end_crop (varsayılan): geniş görünümden ayrıntıya.
    return _zoom_pair(bbox, image_width, image_height, 1.45)


def _crops_equal(first: Crop, second: Crop, tolerance: float = 1e-4) -> bool:
    return (
        abs(first.x - second.x) < tolerance
        and abs(first.y - second.y) < tolerance
        and abs(first.width - second.width) < tolerance
        and abs(first.height - second.height) < tolerance
    )


def _pan_crops(base: Crop, motion: str, image_width: int, image_height: int) -> tuple[Crop, Crop]:
    """Kaydırma hareketi — kadraj boyutu sabit, konum değişir."""
    # Kadrajın kayabileceği en fazla mesafe; sınırlar aşılmaz.
    shift_x = min(0.12, max(0.0, 1.0 - base.width))
    shift_y = min(0.12, max(0.0, 1.0 - base.height))

    def moved(dx: float, dy: float) -> Crop:
        return Crop(
            x=clamp(base.x + dx, 0.0, 1.0 - base.width),
            y=clamp(base.y + dy, 0.0, 1.0 - base.height),
            width=base.width,
            height=base.height,
        )

    if motion == "pan_left":
        return moved(shift_x, 0), moved(-shift_x, 0)
    if motion == "pan_right":
        return moved(-shift_x, 0), moved(shift_x, 0)
    if motion == "pan_up":
        return moved(0, shift_y), moved(0, -shift_y)
    return moved(0, -shift_y), moved(0, shift_y)  # pan_down


def interpolate_crop(start: Crop, end: Crop, t: float, eased: bool = True) -> Crop:
    """İki kadraj arasında yumuşatılmış ara kare."""
    progress = ease_in_out(t) if eased else clamp(t)

    def mix(a: float, b: float) -> float:
        return a + (b - a) * progress

    return Crop(
        x=mix(start.x, end.x),
        y=mix(start.y, end.y),
        width=mix(start.width, end.width),
        height=mix(start.height, end.height),
    )


def crop_to_pixels(crop: Crop, image_width: int, image_height: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) piksel kutusu — Pillow/ffmpeg için."""
    left = int(round(crop.x * image_width))
    top = int(round(crop.y * image_height))
    right = int(round((crop.x + crop.width) * image_width))
    bottom = int(round((crop.y + crop.height) * image_height))

    # Yuvarlama sınırı aşmasın.
    left = max(0, min(left, image_width - 1))
    top = max(0, min(top, image_height - 1))
    right = max(left + 1, min(right, image_width))
    bottom = max(top + 1, min(bottom, image_height))
    return left, top, right, bottom


def validate_crop(crop: Crop, image_width: int, image_height: int) -> list[str]:
    """Render öncesi son denetim. Boş liste = kadraj kullanılabilir."""
    problems: list[str] = []

    if crop.x < 0 or crop.y < 0:
        problems.append("Kadraj negatif koordinat içeriyor")
    if crop.x + crop.width > 1.001 or crop.y + crop.height > 1.001:
        problems.append("Kadraj görsel dışına taşıyor")

    ratio = crop_aspect_ratio(crop, image_width, image_height)
    if abs(ratio - TARGET_ASPECT) > 0.02:
        problems.append(f"Kadraj 9:16 değil (oran {ratio:.3f}, hedef {TARGET_ASPECT:.3f})")

    if crop.width < MIN_CROP_WIDTH:
        problems.append(
            f"Kadraj çok dar ({crop.width:.3f}); render'da bulanıklaşır"
        )

    return problems
