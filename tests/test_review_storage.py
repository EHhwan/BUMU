"""후기 사진: 5MB·형식 검사, 외부 저장소(Supabase Storage) 업로드·교체·삭제, 기존 DB 사진 유지, 마이그레이션"""
import io
import sqlite3

import pytest
from PIL import Image

from app import create_app, storage
from app.extensions import db
from app.models import Review, ReviewPhoto
from conftest import login


def image(fmt="PNG", w=600, h=400):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 80, 40)).save(buf, fmt)
    buf.seek(0)
    return buf


def post_review(client, rid, rating=5, photo=None, name="dish.png", **extra):
    data = {"rating": str(rating), "comment": "", **extra}
    if photo is not None:
        data["photo"] = (photo, name)
    return client.post(f"/recipes/{rid}/review", data=data, content_type="multipart/form-data")


@pytest.fixture
def recipe(make_user, make_recipe):
    a = make_user()
    make_user("cook02", "맛탐험가")
    return make_recipe(a)


@pytest.fixture
def cloud(app, monkeypatch):
    """Supabase Storage 를 흉내 낸다: 올린 것·지운 것을 기록"""
    app.config.update(SUPABASE_URL="https://demo.supabase.co", SUPABASE_SERVICE_KEY="sb_secret_abc",
                      SUPABASE_BUCKET="review-photos")
    calls = {"upload": [], "destroy": [], "fail": False}

    def fake_request(method, url, headers, data=None):
        if calls["fail"]:
            raise storage.StorageError("timeout")
        path = url.split("/storage/v1/object/review-photos/")[1]
        if method == "POST":
            calls["upload"].append({"url": url, "headers": headers, "data": data, "path": path})
        else:
            calls["destroy"].append(path)
        return {}
    monkeypatch.setattr(storage, "_request", fake_request)
    return calls


def only_review(app, rid):
    with app.app_context():
        return db.session.scalars(db.select(Review).where(Review.recipe_id == rid)).one_or_none()


# ---------- 크기·형식 ----------
def test_photo_over_5mb_rejected(app, client, recipe):
    login(client, "cook02")
    big = io.BytesIO(b"\xff\xd8" + b"0" * (5 * 1024 * 1024 + 10))  # 5MB 넘는 파일
    r = post_review(client, recipe, photo=big, name="big.jpg")
    assert r.status_code == 302 and only_review(app, recipe) is None
    assert "5MB" in client.get(r.headers["Location"]).get_data(as_text=True)


@pytest.mark.parametrize("fmt,ok", [("JPEG", True), ("PNG", True), ("WEBP", True), ("GIF", False), ("BMP", False)])
def test_only_jpg_png_webp(app, client, recipe, fmt, ok):
    login(client, "cook02")
    r = post_review(client, recipe, photo=image(fmt), name="dish.jpg")  # 파일 이름이 아니라 내용으로 판단
    assert (only_review(app, recipe) is not None) == ok
    if not ok:
        assert "JPG, PNG, WEBP 사진만" in client.get(r.headers["Location"]).get_data(as_text=True)


# ---------- 외부 저장소 ----------
def test_upload_to_supabase_storage(app, client, recipe, cloud):
    login(client, "cook02")
    post_review(client, recipe, 4, image())
    [sent] = cloud["upload"]
    assert sent["url"].startswith("https://demo.supabase.co/storage/v1/object/review-photos/reviews/review-")
    assert sent["headers"]["apikey"] == "sb_secret_abc" and "Authorization" not in sent["headers"]  # 새 키는 apikey 만
    assert sent["headers"]["Content-Type"] == "image/jpeg" and sent["headers"]["x-upsert"] == "true"
    assert Image.open(io.BytesIO(sent["data"])).format == "JPEG"
    v = only_review(app, recipe)
    assert v.has_photo and v.photo_key == sent["path"]
    assert v.photo_url == f"https://demo.supabase.co/storage/v1/object/public/review-photos/{sent['path']}"
    with app.app_context():
        assert db.session.get(ReviewPhoto, v.id) is None  # DB 에는 사진을 저장하지 않는다
    page = client.get(f"/recipes/{recipe}").get_data(as_text=True)
    assert f'src="{v.photo_url}"' in page
    assert f'<meta property="og:image" content="{v.photo_url}">' in page  # 공유 미리보기에도 그 사진
    # 예전 사진 주소로 와도 저장소 주소로 보낸다
    r = client.get(f"/recipes/reviews/{v.id}/photo.jpg")
    assert r.status_code == 302 and r.headers["Location"] == v.photo_url


def test_legacy_service_role_key_also_sent_as_bearer(app, client, recipe, cloud):
    app.config["SUPABASE_SERVICE_KEY"] = "eyJhbGciOi.legacy.jwt"
    login(client, "cook02")
    post_review(client, recipe, 4, image())
    assert cloud["upload"][0]["headers"]["Authorization"] == "Bearer eyJhbGciOi.legacy.jwt"


def test_replace_and_remove_photo_cleans_storage(app, client, recipe, cloud):
    login(client, "cook02")
    post_review(client, recipe, 4, image())
    first = only_review(app, recipe).photo_key
    post_review(client, recipe, 5, image("JPEG"))
    second = only_review(app, recipe).photo_key
    assert second != first and cloud["destroy"] == [first]
    post_review(client, recipe, 5, remove_photo="1")
    v = only_review(app, recipe)
    assert not v.has_photo and v.photo_url is None and cloud["destroy"] == [first, second]


def test_delete_review_deletes_photo(app, client, recipe, cloud):
    login(client, "cook02")
    post_review(client, recipe, 4, image())
    key = only_review(app, recipe).photo_key
    client.post(f"/recipes/{recipe}/review/delete")
    assert only_review(app, recipe) is None and cloud["destroy"] == [key]


def test_upload_failure_keeps_nothing(app, client, recipe, cloud):
    login(client, "cook02")
    cloud["fail"] = True
    r = post_review(client, recipe, 4, image())
    assert only_review(app, recipe) is None
    assert "사진을 올리지 못했어요" in client.get(r.headers["Location"]).get_data(as_text=True)
    cloud["fail"] = False
    post_review(client, recipe, 4)  # 사진 없이는 저장소를 쓰지 않는다
    assert only_review(app, recipe).rating == 4 and cloud["upload"] == []


def test_storage_off_without_config(app):
    with app.app_context():
        app.config.update(SUPABASE_URL="", SUPABASE_SERVICE_KEY="")
        assert not storage.enabled()
        app.config.update(SUPABASE_URL="https://demo.supabase.co", SUPABASE_SERVICE_KEY="")
        assert not storage.enabled()
        app.config.update(SUPABASE_URL="http://insecure.example", SUPABASE_SERVICE_KEY="k")
        assert not storage.enabled()


def test_old_db_photos_still_shown_when_storage_turned_on(app, client, recipe, monkeypatch):
    login(client, "cook02")
    post_review(client, recipe, 5, image())  # 저장소 설정 전: DB 에 저장
    v = only_review(app, recipe)
    app.config.update(SUPABASE_URL="https://demo.supabase.co", SUPABASE_SERVICE_KEY="k")  # 나중에 저장소를 켜도
    page = client.get(f"/recipes/{recipe}").get_data(as_text=True)
    assert f"/recipes/reviews/{v.id}/photo.jpg" in page
    assert client.get(f"/recipes/reviews/{v.id}/photo.jpg").mimetype == "image/jpeg"


# ---------- 마이그레이션 ----------
def test_existing_reviews_table_gets_new_columns_and_keeps_rows(tmp_path):
    path = tmp_path / "old.db"
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path}"})
    with app.app_context():
        db.engine.dispose()
    # 예전 배포처럼 photo_url·photo_key 칸이 없는 reviews 표로 되돌리고 후기 하나를 넣어 둔다
    con = sqlite3.connect(path)
    con.executescript("""
        PRAGMA foreign_keys=OFF;
        DROP TABLE reviews;
        CREATE TABLE reviews (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, recipe_id INTEGER NOT NULL,
            rating INTEGER NOT NULL, comment VARCHAR(300) NOT NULL, has_photo BOOLEAN NOT NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, UNIQUE (user_id, recipe_id));
        INSERT INTO users (id, username, nickname, password_hash, created_at) VALUES (1, 'old', '옛사람', 'x', '2026-12-01');
        INSERT INTO recipes (id, author_id, title, description, category, servings, cook_time_min, origin, is_public, created_at, updated_at)
            VALUES (1, 1, '옛 레시피', '', '기타', 2, 10, 'user', 1, '2026-12-01', '2026-12-01');
        INSERT INTO reviews VALUES (1, 1, 1, 4, '맛있어요', 0, '2026-12-01', '2026-12-01');
    """)
    con.commit()
    con.close()
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path}"})
    with app.app_context():
        v = db.session.get(Review, 1)
        assert v.comment == "맛있어요" and v.rating == 4 and v.photo_url is None and v.photo_key is None
        db.engine.dispose()
