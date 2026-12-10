"""공공 레시피(식약처 COOKRCP01) 완성 사진·단계별 사진: 저장, 목록 카드·상세·og:image 표시, 기본 이미지"""
import json
import re
from pathlib import Path

from app import public_recipes
from app.extensions import db
from app.models import Recipe

ROWS = json.loads((Path(__file__).parent / "data" / "cookrcp01_real30.json").read_text(encoding="utf-8"))
ROWS = ROWS if isinstance(ROWS, list) else ROWS["COOKRCP01"]["row"]


def test_convert_row_keeps_main_and_step_photos_as_https():
    row = ROWS[0]  # 새우 두부 계란찜: 사진 3장, 단계 3개
    data = public_recipes.convert_row(row)
    info = data["info"]
    assert info["image"] == "https://www.foodsafetykorea.go.kr/uploadimg/cook/10_00028_2.png"
    assert info["step_images"][0] == "https://www.foodsafetykorea.go.kr/uploadimg/cook/20_00028_1.png"
    assert len(info["step_images"]) == len(data["steps"]) == 3
    assert info["parser"] == public_recipes.PARSER_VERSION == 3


def test_step_photo_stays_with_its_step_when_text_missing():
    row = {**ROWS[0], "MANUAL02": "  ", "MANUAL_IMG02": "http://x.example/2.png", "MANUAL_IMG03": "http://x.example/3.png"}
    data = public_recipes.convert_row(row)
    assert len(data["steps"]) == 2  # 글이 빈 2단계는 사진과 함께 빠진다
    assert data["info"]["step_images"] == [public_recipes.image_url(ROWS[0]["MANUAL_IMG01"]), "https://x.example/3.png"]


def test_missing_or_bad_photo_fields():
    row = {**ROWS[0], "ATT_FILE_NO_MAIN": "", "ATT_FILE_NO_MK": "http://x.example/mk.png"}
    assert public_recipes.convert_row(row)["info"]["image"] == "https://x.example/mk.png"  # 대표 없으면 작은 사진
    row = {**ROWS[0], "ATT_FILE_NO_MAIN": "", "ATT_FILE_NO_MK": "", **{f"MANUAL_IMG{i:02d}": "" for i in range(1, 21)}}
    info = public_recipes.convert_row(row)["info"]
    assert info["image"] == "" and info["step_images"] == []
    assert public_recipes.image_url("javascript:alert(1)") == "" and public_recipes.image_url(None) == ""


def test_old_rows_are_refreshed_with_photos(app):
    with app.app_context():
        public_recipes.import_rows(ROWS[:3])
        r = db.session.scalar(db.select(Recipe).where(Recipe.origin == "public"))
        r.extra_info = json.dumps({"source": "x", "parser": 2})  # 사진이 없던 예전 방식
        db.session.commit()
        assert public_recipes.outdated_count() == 1  # 서버를 켤 때 다시 정리할 대상
        public_recipes.import_rows(ROWS[:3], refresh=True)
        assert db.session.get(Recipe, r.id).public_image.startswith("https://")
        assert public_recipes.outdated_count() == 0


def test_public_list_card_and_detail_show_photos(app, client):
    with app.app_context():
        public_recipes.import_rows(ROWS[:3])
        rid = db.session.scalar(db.select(Recipe.id).where(Recipe.title == "새우 두부 계란찜"))
    html = client.get("/?source=public").get_data(as_text=True)
    card = re.search(r'<img class="rm-card-photo" src="([^"]+)" data-fallback="([^"]+)"[^>]*loading="lazy"', html)
    assert card and card.group(1).startswith("https://www.foodsafetykorea.go.kr/") and "/static/defaults/" in card.group(2)
    page = client.get(f"/recipes/{rid}").get_data(as_text=True)
    assert 'class="rm-detail-img" src="https://www.foodsafetykorea.go.kr/uploadimg/cook/10_00028_2.png"' in page
    assert page.count('class="rm-step-img"') == 3 and 'loading="lazy"' in page.split('class="rm-step-img"')[1]
    assert '<meta property="og:image" content="https://www.foodsafetykorea.go.kr/uploadimg/cook/10_00028_2.png">' in page
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S).group(1))
    assert data["image"] == ["https://www.foodsafetykorea.go.kr/uploadimg/cook/10_00028_2.png"]


def test_category_default_image_when_no_photo(client, make_user, make_recipe):
    a = make_user()
    rid = make_recipe(a, "들기름 비빔국수", category="면")
    make_recipe(a, "기타 요리", category="기타")
    html = client.get("/").get_data(as_text=True)
    assert '<img class="rm-card-photo is-default" src="/static/defaults/noodle.jpg"' in html
    assert '<img class="rm-card-photo is-default" src="/static/defaults/etc.jpg"' in html
    page = client.get(f"/recipes/{rid}").get_data(as_text=True)
    assert 'class="rm-detail-img is-default" src="/static/defaults/noodle.jpg"' in page
    assert f'<meta property="og:image" content="http://localhost/recipes/{rid}/card.png">' in page  # 공유는 이름이 들어간 카드
    assert '"image": ["http://localhost/static/defaults/noodle.jpg"]' in page                    # 검색용 구조화 데이터는 기본 그림
    for slug in ("rice", "noodle", "soup", "side", "grill", "salad", "dessert", "etc"):
        assert client.get(f"/static/defaults/{slug}.jpg").status_code == 200


def test_review_photo_used_when_recipe_has_no_own_photo(app, client, make_user, make_recipe):
    import io
    from PIL import Image
    from conftest import login
    a = make_user()
    make_user("cook02", "맛탐험가")
    rid = make_recipe(a, "김치볶음밥")
    login(client, "cook02")
    buf = io.BytesIO()
    Image.new("RGB", (300, 200)).save(buf, "PNG")
    buf.seek(0)
    client.post(f"/recipes/{rid}/review", data={"rating": "5", "photo": (buf, "a.png")}, content_type="multipart/form-data")
    html = client.get("/").get_data(as_text=True)
    assert re.search(r'<img class="rm-card-photo" src="/recipes/reviews/\d+/photo.jpg"', html)
