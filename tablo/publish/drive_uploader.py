"""Üretilen videoyu Google Drive klasörüne yükler.

Yetkilendirme BİR KEZ `vid/drive_yetkilendir.py` ile yapılır ve
`vid/drive_token.json` üretilir. Bu modül yalnızca o token'ı kullanır; tarayıcı
açmaz, kullanıcı etkileşimi istemez — gece 02:00'de çalışabilmesi şart.

Kapsam `drive.file`: uygulamanın kendi oluşturduğu dosyalar. Drive'ın geri
kalanı görünmez. Yükleme dışında bir şey yapamaz.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Ömer'in hedef klasörü:
# https://drive.google.com/drive/folders/1tj4qBPxUO81jNPVL6p1WBGmWs8u6mccE
DEFAULT_FOLDER_ID = "1tj4qBPxUO81jNPVL6p1WBGmWs8u6mccE"

SCOPES = ["https://www.googleapis.com/auth/drive.file"]

# 20-35 MB'lık videolar için parçalı yükleme: bağlantı koparsa baştan
# başlamaz, ayrıca ilerleme raporlanabilir.
CHUNK_SIZE = 4 * 1024 * 1024


class DriveError(RuntimeError):
    """Drive yüklemesi başarısız."""


@dataclass
class DriveFile:
    file_id: str
    name: str
    link: str


def find_token(start: Path | None = None) -> Path | None:
    """`drive_token.json`ı yukarı doğru arar (vid/ kökünde durur)."""
    base = start or Path(__file__).resolve()
    for parent in base.parents:
        candidate = parent / "drive_token.json"
        if candidate.is_file():
            return candidate
    return None


def _service(token_file: Path | None = None):
    path = token_file or find_token()
    if not path:
        raise DriveError(
            "drive_token.json bulunamadı. Önce bir kez çalıştır: "
            "python drive_yetkilendir.py"
        )
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as exc:  # noqa: BLE001
        raise DriveError(f"Google API kütüphaneleri eksik: {exc}") from exc

    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if not creds.valid:
        if not (creds.expired and creds.refresh_token):
            raise DriveError(
                "Drive token geçersiz ve yenilenemiyor. drive_yetkilendir.py'yi tekrar çalıştır."
            )
        creds.refresh(Request())
        # Yenilenen erişim anahtarı diske yazılır; yoksa her koşuda yeniden
        # yenilenir ve gereksiz istek atılır.
        path.write_text(creds.to_json(), encoding="utf-8")
    return build("drive", "v3", credentials=creds)


def upload_file(
    source: Path,
    *,
    name: str | None = None,
    folder_id: str = DEFAULT_FOLDER_ID,
    token_file: Path | None = None,
    on_progress=None,
) -> DriveFile:
    """Dosyayı klasöre yükler ve (id, ad, link) döndürür.

    `name` verilmezse dosyanın kendi adı kullanılır. Videolar hep `final.mp4`
    olarak üretildiği için çağıran tarafın anlamlı bir ad vermesi beklenir —
    yoksa klasörde dokuz tane `final.mp4` birikir.
    """
    if not source.is_file():
        raise DriveError(f"Yüklenecek dosya yok: {source}")
    if source.stat().st_size == 0:
        raise DriveError(f"Yüklenecek dosya boş: {source}")

    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    service = _service(token_file)
    media = MediaFileUpload(
        str(source), mimetype="video/mp4", chunksize=CHUNK_SIZE, resumable=True
    )
    request = service.files().create(
        body={"name": name or source.name, "parents": [folder_id]},
        media_body=media,
        fields="id,name,webViewLink",
    )

    try:
        response = None
        while response is None:
            status, response = request.next_chunk()
            if status and on_progress:
                on_progress(int(status.progress() * 100))
    except HttpError as exc:
        if exc.resp.status == 404:
            raise DriveError(
                f"Drive klasörü bulunamadı ({folder_id}). Yetkilendirilen hesabın "
                "bu klasöre yazma izni var mı?"
            ) from exc
        raise DriveError(f"Drive yüklemesi başarısız: {exc}") from exc

    return DriveFile(
        file_id=response["id"],
        name=response["name"],
        link=response.get("webViewLink", ""),
    )


def verify_upload(
    file_id: str, expected_size: int, *, token_file: Path | None = None
) -> bool:
    """Drive'daki dosyanın gerçekten eksiksiz durduğunu doğrular.

    Yerel kopyayı silmeden önce ZORUNLU. "İstek hata vermedi" ile "dosya
    karşıda eksiksiz duruyor" aynı şey değildir ve silme geri alınamaz.

    Ayrıca dosyanın çöp kutusunda olmadığı kontrol edilir: bu klasörde
    yüklenmiş videoların çöpe taşındığı görüldü, ve çöpteki bir dosya ~30 gün
    sonra kalıcı siliniyor. Çöpteki kopya yedek sayılmaz.
    """
    from googleapiclient.errors import HttpError

    service = _service(token_file)
    try:
        meta = service.files().get(fileId=file_id, fields="size,trashed").execute()
    except HttpError as exc:
        raise DriveError(f"Drive dosyası okunamadı ({file_id}): {exc}") from exc

    if meta.get("trashed"):
        return False
    try:
        return int(meta.get("size", 0)) == int(expected_size)
    except (TypeError, ValueError):
        return False


def video_name(slug: str, title: str = "") -> str:
    """Drive'da görünecek dosya adı.

    Klasörde slug yerine okunur bir ad daha kullanışlı; slug yine sonda
    tutuluyor ki hangi projeden geldiği kaybolmasın.
    """
    temiz = "".join(ch for ch in title if ch not in '\\/:*?"<>|').strip()
    return f"{temiz} [{slug}].mp4" if temiz else f"{slug}.mp4"
