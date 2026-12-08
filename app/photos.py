"""후기 사진 처리: 사진이 맞는지 확인하고, 방향을 바로잡고, 위치 정보(EXIF)를 지우고, 줄여서 JPEG 로 만든다."""
import io

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_MB = 5
ALLOWED_FORMATS = {"JPEG": "JPG", "PNG": "PNG", "WEBP": "WEBP"}  # 파일 이름이 아니라 실제 내용으로 확인한다
MAX_SIDE = 1280          # 긴 쪽을 이 크기로 줄인다 (휴대폰 사진 4000px → 1280px)
JPEG_QUALITY = 82
Image.MAX_IMAGE_PIXELS = 50_000_000  # 아주 큰 그림으로 서버 메모리를 다 쓰게 하는 공격 방지


class PhotoError(ValueError):
    pass


def prepare_photo(file_storage):
    """업로드한 파일 → (jpeg bytes, width, height). 사진이 아니면 PhotoError."""
    raw = file_storage.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if not raw:
        raise PhotoError("사진 파일이 비어 있어요.")
    if len(raw) > MAX_UPLOAD_MB * 1024 * 1024:
        raise PhotoError(f"사진은 {MAX_UPLOAD_MB}MB까지 올릴 수 있어요.")
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise PhotoError("사진을 읽지 못했어요. JPG나 PNG 사진으로 올려 주세요.") from None
    if img.format not in ALLOWED_FORMATS:
        raise PhotoError("JPG, PNG, WEBP 사진만 올릴 수 있어요.")
    img = ImageOps.exif_transpose(img)  # 휴대폰 사진이 옆으로 누워 보이지 않게
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        img = img.convert("RGBA")
        bg.paste(img, mask=img.split()[-1])
        img = bg
    img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)  # EXIF(위치 등)는 넣지 않는다
    return out.getvalue(), img.width, img.height
