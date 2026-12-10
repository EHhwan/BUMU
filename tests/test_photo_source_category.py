"""AI 믹스 카테고리(요리 이름으로), 사진 출처 표시, 원본 두 레시피 사진 반반"""
import io
import json
import re

import pytest
from PIL import Image
from conftest import MIX_ANSWER, login

from app.extensions import db
from app.models import Recipe, RecipeSource
from app.recipe_util import guess_category

PUBLIC_IMG = "https://www.foodsafetykorea.go.kr/uploadimg/cook/10_00037_2.png"


@pytest.mark.parametrize("title,expected", [
    ("초록빛 시금치 감자 수프", "국·탕·찌개"), ("사과 순두부 소스 들기름 비빔국수", "면"), ("시원한 파프리카 물김치 국수", "면"),
    ("표고버섯 순한 된장국", "국·탕·찌개"), ("고추장 라따뚜이 크림 리소토", "밥·덮밥·볶음밥"), ("대파 불고기 달걀덮밥", "밥·덮밥·볶음밥"),
    ("김치 콩나물밥", "밥·덮밥·볶음밥"), ("크림 떡볶이", "간식·디저트"), ("양배추 감자전", "구이·찜·볶음"),
    ("김치볶음밥 배추롤", "반찬"), ("닭가슴살 카프레제", "샐러드"), ("알 수 없는 요리", "기타"),
])
def test_guess_category(title, expected):
    assert guess_category(title) == expected


def test_saved_mix_gets_category_from_result_title(app, client, make_user, make_recipe, fake_ai):
    a = make_user()
    b = make_user("other01", "민수")
    side = make_recipe(a, "시금치 무침", category="반찬")
    soup = make_recipe(b, "감자 양파 수프", category="국·탕·찌개")
    fake_ai({**MIX_ANSWER, "title": "초록빛 시금치 감자 수프"})
    login(client)
    draft_url = client.post("/mix", data={"own": side, "other": soup, "servings": 2}).headers["Location"]
    assert 'value="국·탕·찌개" selected' in client.get(draft_url.replace("/ai/drafts/", "/recipes/new?draft=")).get_data(as_text=True) \
        or "국·탕·찌개" in client.get("/recipes/new?draft=" + draft_url.rsplit("/", 1)[1]).get_data(as_text=True)
    rid = int(client.post(draft_url + "/save").headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        assert db.session.get(Recipe, rid).category == "국·탕·찌개"  # 첫 원본(반찬)이 아니라 결과 요리 이름으로


def make_mix(app, make_recipe, author, title, a_id, b_id, category):
    rid = make_recipe(author, title=title, origin="ai_mix", category=category)
    with app.app_context():
        r = db.session.get(Recipe, rid)
        a, b = db.session.get(Recipe, a_id), db.session.get(Recipe, b_id)
        r.sources = [RecipeSource(position=1, source_recipe_id=a.id, source_title=a.title, source_author="x"),
                     RecipeSource(position=2, source_recipe_id=b.id, source_title=b.title, source_author="y")]
        db.session.commit()
    return rid


def test_admin_recategorize_only_untouched_mixes(app, client, make_user, make_recipe):
    boss = make_user("boss01", "관리자")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    side = make_recipe(boss, "시금치 무침", category="반찬")
    soup = make_recipe(boss, "감자 양파 수프", category="국·탕·찌개")
    wrong = make_mix(app, make_recipe, boss, "초록빛 시금치 감자 수프", side, soup, "반찬")        # 첫 원본 카테고리 그대로
    edited = make_mix(app, make_recipe, boss, "시금치 감자 국수", side, soup, "샐러드")             # 사용자가 직접 바꾼 것
    ok = make_mix(app, make_recipe, boss, "시금치 감자 무침", side, soup, "반찬")                  # 이미 맞음
    login(client, "boss01")
    r = client.post("/admin/recipes/recategorize")
    assert "1개의 카테고리를 다시 정했어요" in client.get(r.headers["Location"]).get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Recipe, wrong).category == "국·탕·찌개"
        assert db.session.get(Recipe, edited).category == "샐러드" and db.session.get(Recipe, ok).category == "반찬"


def public_recipe(app, make_recipe, author, title, category, image):
    rid = make_recipe(author, title=title, origin="public", category=category)
    with app.app_context():
        db.session.get(Recipe, rid).extra_info = json.dumps({"image": image, "parser": 3})
        db.session.commit()
    return rid


def card_media(html, rid):
    """목록(둘러보기)의 그 레시피 카드 HTML"""
    for part in html.split('<article class="rm-card">')[1:]:
        part = part.split("</article>")[0]
        if f'href="/recipes/{rid}"' in part:
            return part
    raise AssertionError(f"카드 {rid} 없음")


def test_photo_source_labels_on_cards(app, client, make_user, make_recipe):
    a = make_user()
    pub = public_recipe(app, make_recipe, a, "된장국", "국·탕·찌개", PUBLIC_IMG)
    plain = make_recipe(a, "들기름 비빔국수", category="면")
    assert "식품의약품안전처</span>" in card_media(client.get("/?source=public").get_data(as_text=True), pub)
    assert 'rm-photo-src-default">기본 이미지</span>' in card_media(client.get("/").get_data(as_text=True), plain)


def test_mix_without_photo_shows_two_source_photos_then_user_photo_wins(app, client, make_user, make_recipe):
    a = make_user()
    make_user("cook02", "맛탐험가")
    p1 = public_recipe(app, make_recipe, a, "된장국", "국·탕·찌개", PUBLIC_IMG)
    p2 = public_recipe(app, make_recipe, a, "새우 두부 계란찜", "반찬", "https://www.foodsafetykorea.go.kr/uploadimg/cook/10_00028_2.png")
    mix = make_mix(app, make_recipe, a, "된장 계란찜 덮밥", p1, p2, "밥·덮밥·볶음밥")
    html = client.get("/recipes?source=ai").get_data(as_text=True)
    card = card_media(html, mix)
    assert 'class="rm-split"' in card and PUBLIC_IMG in card and "10_00028_2.png" in card
    assert "원본 레시피 사진</span>" in card
    detail = client.get(f"/recipes/{mix}").get_data(as_text=True)
    assert "원본 두 레시피의 사진을 보여 줘요" in detail and 'href="#reviews">후기로 사진을 올려 주세요' in detail
    assert f'<meta property="og:image" content="http://localhost/recipes/{mix}/card.png">' in detail  # AI 믹스는 공유 카드
    # 사용자가 완성 사진을 올리면 그 사진으로 바뀐다
    login(client, "cook02")
    buf = io.BytesIO()
    Image.new("RGB", (300, 200)).save(buf, "PNG")
    buf.seek(0)
    client.post(f"/recipes/{mix}/review", data={"rating": "5", "photo": (buf, "a.png")}, content_type="multipart/form-data")
    card = card_media(client.get("/recipes?source=ai").get_data(as_text=True), mix)
    assert 'class="rm-split"' not in card and "만들어 본 사람 사진</span>" in card
    detail = client.get(f"/recipes/{mix}").get_data(as_text=True)
    assert "사진: 맛탐험가님이 ‘만들어 봤어요’ 후기로 올린 사진이에요" in detail
    assert re.search(r'<meta property="og:image" content="http://localhost/recipes/reviews/\d+/photo.jpg">', detail)


def test_mix_with_no_source_photos_uses_default(app, client, make_user, make_recipe):
    a = make_user()
    s1, s2 = make_recipe(a, "김치볶음밥"), make_recipe(a, "대파 달걀 덮밥")
    mix = make_mix(app, make_recipe, a, "대파 달걀 김치볶음밥", s1, s2, "밥·덮밥·볶음밥")
    detail = client.get(f"/recipes/{mix}").get_data(as_text=True)
    assert 'class="rm-split"' not in detail and "아직 사진이 없어서 기본 이미지를 보여 줘요" in detail


def test_public_detail_note(app, client, make_user, make_recipe):
    pub = public_recipe(app, make_recipe, make_user(), "된장국", "국·탕·찌개", PUBLIC_IMG)
    assert "사진: 식품의약품안전처 (원본 레시피에 함께 실린 사진이에요)" in client.get(f"/recipes/{pub}").get_data(as_text=True)
