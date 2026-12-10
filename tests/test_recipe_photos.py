"""레시피 사진: 대표 사진·단계별 사진 등록·수정(순서 바꾸기·빼기·바꾸기), 외부 저장소, 권한,
그리고 작성자가 자기 레시피에 쓴 후기는 별점·순위에 넣지 않기"""
import io
import re

import pytest
from PIL import Image

from app import storage
from app.extensions import db
from app.models import Recipe, RecipePhoto, Review
from app.services import popular_this_week, review_stats
from conftest import login

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}


def jpg(color=(200, 80, 40), w=800, h=600, fmt="JPEG"):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, fmt)
    buf.seek(0)
    return buf


def form(title="엄마표 김치볶음밥", steps=("김치를 볶아요", "밥을 넣어요", "참기름을 둘러요"), ids=None, **extra):
    data = {"title": title, "description": "", "category": "밥·덮밥·볶음밥", "servings": "2", "cook_time_min": "15",
            "visibility": "public", "ing_name": ["밥", "김치"], "ing_qty": ["2", "200"], "ing_unit": ["공기", "g"],
            "step": list(steps), "step_photo": [str(i) if i else "" for i in (ids or [None] * len(steps))]}
    data.update(extra)
    return data


def post_new(client, **kw):
    return client.post("/recipes/new", data=form(**kw), content_type="multipart/form-data", headers=UA)


def photos(app, rid):
    with app.app_context():
        return {p.step: p.id for p in db.session.scalars(db.select(RecipePhoto).where(RecipePhoto.recipe_id == rid))}


def newest(app):
    with app.app_context():
        return db.session.scalars(db.select(Recipe).order_by(Recipe.id.desc())).first().id


@pytest.fixture
def cloud(app, monkeypatch):
    app.config.update(SUPABASE_URL="https://demo.supabase.co", SUPABASE_SERVICE_KEY="sb_secret_abc", SUPABASE_BUCKET="review-photos")
    calls = {"upload": [], "destroy": [], "fail": False}

    def fake_request(method, url, headers, data=None):
        if calls["fail"]:
            raise storage.StorageError("timeout")
        path = url.split("/storage/v1/object/review-photos/")[1]
        (calls["upload"] if method == "POST" else calls["destroy"]).append(path)
        return {}
    monkeypatch.setattr(storage, "_request", fake_request)
    return calls


def test_new_recipe_with_main_and_step_photos(app, client, make_user):
    make_user()
    login(client)
    r = post_new(client, photo=(jpg(), "main.jpg"), step_photo_file_2=(jpg((20, 120, 60)), "step.png"))
    assert r.status_code == 302
    rid = newest(app)
    got = photos(app, rid)
    assert set(got) == {0, 2}
    with app.app_context():
        rec = db.session.get(Recipe, rid)
        assert rec.main_photo_url == f"/recipes/photos/{got[0]}.jpg"
        assert rec.step_images == ["", f"/recipes/photos/{got[2]}.jpg", ""]
    html = client.get(f"/recipes/{rid}", headers=UA).get_data(as_text=True)
    assert "작성자 사진" in html and f"/recipes/photos/{got[2]}.jpg" in html and "님이 올린 사진이에요" in html
    res = client.get(f"/recipes/photos/{got[0]}.jpg")
    assert res.status_code == 200 and res.mimetype == "image/jpeg"
    assert "작성자 사진" in client.get("/recipes?source=user", headers=UA).get_data(as_text=True)  # 목록 카드에도


def test_edit_reorder_replace_and_remove(app, client, make_user):
    make_user()
    login(client)
    post_new(client, photo=(jpg(), "main.jpg"), step_photo_file_1=(jpg(), "a.jpg"), step_photo_file_3=(jpg(), "c.jpg"))
    rid = newest(app)
    p = photos(app, rid)
    # 1·3단계 순서를 바꾸고 빈 단계 줄을 끼워 넣어도 사진이 글을 따라간다
    client.post(f"/recipes/{rid}/edit", content_type="multipart/form-data", headers=UA,
                data=form(steps=("참기름을 둘러요", "", "밥을 넣어요", "김치를 볶아요"), ids=[p[3], None, None, p[1]]))
    q = photos(app, rid)
    assert q == {0: p[0], 1: p[3], 3: p[1]}
    # 1단계 사진 바꾸기, 3단계 사진 빼기(번호를 안 보냄), 대표 사진 빼기
    client.post(f"/recipes/{rid}/edit", content_type="multipart/form-data", headers=UA,
                data=form(steps=("참기름을 둘러요", "밥을 넣어요", "김치를 볶아요"), ids=[q[1], None, None],
                          step_photo_file_1=(jpg((0, 0, 255)), "new.jpg"), remove_photo="1"))
    r = photos(app, rid)
    assert set(r) == {1} and r[1] not in p.values()
    with app.app_context():
        assert db.session.get(Recipe, rid).main_photo_url is None
        assert db.session.get(RecipePhoto, p[1]) is None and db.session.get(RecipePhoto, p[0]) is None


def test_bad_photo_changes_nothing(app, client, make_user):
    make_user()
    login(client)
    r = post_new(client, step_photo_file_2=(io.BytesIO(b"not an image"), "x.jpg"))
    assert r.status_code == 400 and "2단계 사진" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Recipe.id))) == 0


def test_cannot_take_other_recipes_photo(app, client, make_user):
    make_user()
    make_user("cook02", "다른사람")
    login(client, "cook02")
    post_new(client, title="남의 레시피", photo=(jpg(), "m.jpg"), step_photo_file_1=(jpg(), "s.jpg"))
    theirs = photos(app, newest(app))
    client.post("/logout")
    login(client)
    post_new(client, ids=[theirs[1], theirs[0], None])  # 남의 사진 번호를 보내도 무시
    mine = newest(app)
    assert photos(app, mine) == {} and photos(app, mine - 1) == theirs


def test_private_recipe_photo_hidden(app, client, make_user):
    make_user()
    make_user("cook02", "다른사람")
    login(client)
    post_new(client, photo=(jpg(), "m.jpg"), visibility="private")
    pid = photos(app, newest(app))[0]
    assert client.get(f"/recipes/photos/{pid}.jpg").status_code == 200
    client.post("/logout")
    login(client, "cook02")
    assert client.get(f"/recipes/photos/{pid}.jpg").status_code == 404


def test_cloud_upload_replace_delete(app, client, make_user, cloud):
    make_user()
    login(client)
    post_new(client, photo=(jpg(), "m.jpg"), step_photo_file_1=(jpg(), "s.jpg"))
    rid = newest(app)
    assert len(cloud["upload"]) == 2 and all(path.startswith("recipes/recipe-") for path in cloud["upload"])
    with app.app_context():
        rec = db.session.get(Recipe, rid)
        assert rec.main_photo_url.startswith("https://demo.supabase.co/storage/v1/object/public/review-photos/recipes/")
    old_main = cloud["upload"][0]
    client.post(f"/recipes/{rid}/edit", content_type="multipart/form-data", headers=UA,
                data=form(ids=[photos(app, rid)[1], None, None], photo=(jpg((1, 2, 3)), "m2.jpg")))
    assert cloud["destroy"] == [old_main]  # 바꾼 예전 대표 사진은 저장소에서도 지운다
    client.post(f"/recipes/{rid}/delete", headers=UA)
    assert len(cloud["destroy"]) == 3  # 레시피를 지우면 남은 사진 2장도


def test_cloud_failure_keeps_recipe_text(app, client, make_user, cloud):
    make_user()
    login(client)
    cloud["fail"] = True
    r = post_new(client, photo=(jpg(), "m.jpg"))
    assert r.status_code == 302
    page = client.get(r.headers["Location"], headers=UA).get_data(as_text=True)
    assert "사진을 올리지 못했어요" in page
    rid = newest(app)
    assert photos(app, rid) == {}
    with app.app_context():
        assert db.session.get(Recipe, rid).title == "엄마표 김치볶음밥"


def test_self_review_not_counted(app, client, make_user, make_recipe):
    me = make_user()
    other = make_user("cook02", "다른사람")
    mine = make_recipe(me, "내 김치볶음밥")
    theirs = make_recipe(other, "남의 된장찌개", category="국·탕·찌개")
    with app.app_context():
        db.session.add_all([Review(recipe_id=mine, user_id=me, rating=5, comment="내가 최고"),
                            Review(recipe_id=theirs, user_id=me, rating=4, comment="맛있어요")])
        db.session.commit()
        stats = review_stats([mine, theirs])
        assert stats.get(mine, {}).get("count", 0) == 0 and stats[theirs]["count"] == 1
        assert [r.id for r in popular_this_week(2)][0] == theirs  # 자기 후기로는 순위가 오르지 않는다
    login(client)
    html = client.get(f"/recipes/{mine}", headers=UA).get_data(as_text=True)
    assert "내 레시피에 남긴 후기는 별점 평균과 순위에 넣지 않아요" in html and "작성자" in html
    assert re.search(r"레시피 수정에서 대표 사진을 올려 보세요", html)
