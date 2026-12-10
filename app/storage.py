"""후기·레시피 사진 외부 저장소 (Supabase Storage).

Render 무료 서버는 재배포·재시작 때 서버에 저장한 파일이 사라지므로, 사진은 Supabase Storage 의 공개 버킷에 올리고
주소만 DB 에 남긴다. 설정이 없으면 enabled() 가 False 이고, 그때는 예전처럼 DB 에 저장한다 (개발·자동 테스트용).

- SUPABASE_URL: 프로젝트 주소 (https://xxxx.supabase.co)
- SUPABASE_SERVICE_KEY: 서버 전용 비밀 키 (secret key 'sb_secret_...' 또는 예전 service_role 키). 절대 화면·GitHub 에 두지 않는다
- SUPABASE_BUCKET: 버킷 이름 (기본 review-photos, 공개(Public) 버킷이어야 사진이 보인다)

별도 라이브러리 없이 Storage REST API 를 바로 부른다."""
import json
import urllib.error
import urllib.parse
import urllib.request

from flask import current_app

FOLDER = "reviews"
TIMEOUT_SEC = 20


class StorageError(Exception):
    pass


def _config():
    cfg = current_app.config
    url, key = (cfg.get("SUPABASE_URL") or "").rstrip("/"), cfg.get("SUPABASE_SERVICE_KEY") or ""
    if not url.startswith("https://") or not key:
        return None
    return {"url": url, "key": key, "bucket": cfg.get("SUPABASE_BUCKET") or "review-photos"}


def enabled():
    return _config() is not None


def _headers(key, **extra):
    h = {"apikey": key, **extra}
    if key.startswith("eyJ"):  # 예전 service_role 키(JWT)는 Authorization 에도 넣는다. 새 sb_secret_ 키는 apikey 만
        h["Authorization"] = f"Bearer {key}"
    return h


def _request(method, url, headers, data=None):
    """Supabase API 호출 (테스트에서는 이 함수를 가짜로 바꾼다)"""
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            body = resp.read().decode() or "{}"
            return json.loads(body)
    except urllib.error.HTTPError as e:
        raise StorageError(f"HTTP {e.code}: {e.read()[:200]!r}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise StorageError(str(e)) from None


def _object_url(cfg, path, public=False):
    quoted = urllib.parse.quote(path)
    return f"{cfg['url']}/storage/v1/object/{'public/' if public else ''}{cfg['bucket']}/{quoted}"


def upload(jpeg_bytes, name, folder=FOLDER):
    """JPEG 를 올리고 (공개 주소, 버킷 안의 경로) 를 돌려준다. 실패하면 StorageError.
    folder: reviews(후기 사진) 또는 recipes(작성자가 올린 레시피 사진)"""
    cfg = _config()
    if cfg is None:
        raise StorageError("저장소 설정(SUPABASE_URL·SUPABASE_SERVICE_KEY)이 없어요.")
    path = f"{folder}/{name}.jpg"
    _request("POST", _object_url(cfg, path), _headers(cfg["key"], **{
        "Content-Type": "image/jpeg", "x-upsert": "true", "cache-control": "max-age=31536000"}), jpeg_bytes)
    return _object_url(cfg, path, public=True), path


def delete(path):
    """저장소에서 사진 지우기. 실패해도 화면 동작은 계속한다 (로그만 남김)."""
    cfg = _config()
    if cfg is None or not path:
        return
    try:
        _request("DELETE", _object_url(cfg, path), _headers(cfg["key"]))
    except StorageError:
        current_app.logger.warning("Supabase 사진 삭제 실패: %s", path)
