"""후기 사진 외부 저장소 (Cloudinary 무료 플랜).

Render 무료 서버는 재배포·재시작 때 서버에 저장한 파일이 사라지므로, 사진은 Cloudinary 에 올리고 주소만 DB 에 남긴다.
CLOUDINARY_URL(cloudinary://API_KEY:API_SECRET@CLOUD_NAME)이 없으면 enabled() 가 False 이고,
그때는 예전처럼 DB 에 저장한다 (내 컴퓨터 개발·자동 테스트용).

별도 라이브러리 없이 Cloudinary 의 업로드 API(서명된 요청)를 바로 부른다."""
import base64
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import current_app

FOLDER = "recipe-mix/reviews"
TIMEOUT_SEC = 20


class StorageError(Exception):
    pass


def _config():
    raw = current_app.config.get("CLOUDINARY_URL") or ""
    if not raw.startswith("cloudinary://"):
        return None
    u = urllib.parse.urlsplit(raw)
    if not (u.username and u.password and u.hostname):
        return None
    return {"key": urllib.parse.unquote(u.username), "secret": urllib.parse.unquote(u.password), "cloud": u.hostname}


def enabled():
    return _config() is not None


def _sign(params, secret):
    """Cloudinary 서명: 값들을 이름 순으로 'a=1&b=2' 로 잇고 API_SECRET 을 붙인 SHA-1"""
    text = "&".join(f"{k}={params[k]}" for k in sorted(params))
    return hashlib.sha1((text + secret).encode()).hexdigest()


def _post(url, fields):
    """Cloudinary API 호출 (테스트에서는 이 함수를 가짜로 바꾼다)"""
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise StorageError(f"HTTP {e.code}: {e.read()[:200]!r}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise StorageError(str(e)) from None


def upload(jpeg_bytes, public_id):
    """JPEG 를 올리고 (주소, 저장소 안의 이름) 을 돌려준다. 실패하면 StorageError."""
    cfg = _config()
    if cfg is None:
        raise StorageError("저장소 설정(CLOUDINARY_URL)이 없어요.")
    params = {"folder": FOLDER, "public_id": public_id, "timestamp": str(int(time.time()))}
    fields = {**params, "api_key": cfg["key"], "signature": _sign(params, cfg["secret"]),
              "file": "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode()}
    res = _post(f"https://api.cloudinary.com/v1_1/{cfg['cloud']}/image/upload", fields)
    url, key = res.get("secure_url"), res.get("public_id")
    if not url or not key:
        raise StorageError(f"올린 결과가 이상해요: {str(res)[:200]}")
    return url, key


def delete(key):
    """저장소에서 사진 지우기. 실패해도 화면 동작은 계속한다 (로그만 남김)."""
    cfg = _config()
    if cfg is None or not key:
        return
    params = {"public_id": key, "timestamp": str(int(time.time()))}
    try:
        _post(f"https://api.cloudinary.com/v1_1/{cfg['cloud']}/image/destroy",
              {**params, "api_key": cfg["key"], "signature": _sign(params, cfg["secret"])})
    except StorageError:
        current_app.logger.warning("Cloudinary 사진 삭제 실패: %s", key)
