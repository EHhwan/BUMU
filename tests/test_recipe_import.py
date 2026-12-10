"""붙여넣기로 레시피 등록: 메모·블로그 글 → AI 가 등록 칸을 채움 (저장은 사용자가 확인한 뒤)"""
from conftest import login

from app import ai
from app.extensions import db
from app.models import EventStat, Recipe

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}
MEMO = """엄마표 김치볶음밥 2인분
밥 두 공기, 신김치 한 컵 반, 대파 반 대, 스팸 반 캔
간장 1숟갈, 참기름 조금
파기름 내고 스팸 볶다가 김치 넣고 3분, 밥 넣고 간장으로 간하기"""
ANSWER = {
    "title": "엄마표 김치볶음밥", "description": "", "category": "밥·덮밥·볶음밥", "servings": 2, "cook_time_min": 15,
    "ingredients": [{"name": "밥", "quantity": 2, "unit": "공기"}, {"name": "신김치", "quantity": 1.5, "unit": "컵"},
                    {"name": "대파", "quantity": 0.5, "unit": "대"}, {"name": "참기름", "quantity": None, "unit": "약간"}],
    "steps": ["대파를 볶아 파기름을 내요.", "스팸을 볶다가 김치를 넣고 3분 볶아요.", "밥을 넣고 간장으로 간해요."],
}


def test_import_fills_form_without_saving(app, client, make_user, fake_ai):
    make_user()
    login(client)
    page = client.get("/recipes/new").get_data(as_text=True)
    assert "메모·블로그 글 붙여넣기" in page and 'action="/recipes/new/import"' in page
    m = fake_ai(ANSWER)
    r = client.post("/recipes/new/import", data={"paste": MEMO}, headers=UA)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "AI가 칸을 채웠어요" in html
    assert 'value="엄마표 김치볶음밥"' in html and 'value="신김치"' in html and 'value="1.5"' in html and 'value="컵"' in html
    assert 'value="1/2"' in html or 'value="0.5"' in html                          # 반 대
    assert "스팸을 볶다가 김치를 넣고 3분 볶아요." in html
    assert 'name="imported" value="1"' in html and "<<<" in m.prompts[0] and "두 공기" in m.prompts[0]
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Recipe.id))) == 0          # 아직 저장 안 됨
    # 사용자가 확인하고 등록하면 그때 저장되고, '붙여넣기 후 등록'이 세어진다
    client.post("/recipes/new", data={"title": "엄마표 김치볶음밥", "category": "밥·덮밥·볶음밥", "servings": 2,
                                      "cook_time_min": 15, "ing_name": ["밥"], "ing_qty": ["2"], "ing_unit": ["공기"],
                                      "step": ["볶기"], "visibility": "public", "imported": "1"}, headers=UA)
    with app.app_context():
        assert db.session.scalar(db.select(Recipe.title)) == "엄마표 김치볶음밥"
        counts = {e.name: e.count for e in db.session.scalars(db.select(EventStat))}
    assert counts["recipe_import"] == 1 and counts["recipe_import_save"] == 1


def test_import_guards(app, client, make_user, fake_ai):
    assert client.post("/recipes/new/import", data={"paste": MEMO}).status_code == 302  # 로그인 필요
    make_user()
    login(client)
    r = client.post("/recipes/new/import", data={"paste": "짧음"})
    assert r.status_code == 400 and "10자 이상" in r.get_data(as_text=True)
    fake_ai({"not_recipe": True})
    r = client.post("/recipes/new/import", data={"paste": "오늘 날씨가 정말 좋아서 산책을 다녀왔다."})
    assert r.status_code == 422 and "레시피 글로 보이지 않아요" in r.get_data(as_text=True)
    assert "오늘 날씨가 정말 좋아서" in r.get_data(as_text=True)  # 붙여 넣은 글은 그대로 남겨 둠
    fake_ai(exc=RuntimeError("503 overloaded"))
    r = client.post("/recipes/new/import", data={"paste": MEMO})
    assert r.status_code == 503 and "AI 서버가 지금 붐벼요" in r.get_data(as_text=True)
    m = fake_ai(ANSWER)
    client.post("/recipes/new/import", data={"paste": "가" * 5000})
    assert "가" * ai.IMPORT_MAX in m.prompts[0] and "가" * (ai.IMPORT_MAX + 1) not in m.prompts[0]  # 3,000자까지만


def test_validate_import_cleans_answer():
    out = ai.validate_import({"title": "  들기름 막국수 ", "category": "없는 종류", "servings": 99, "cook_time_min": "abc",
                              "ingredients": [{"name": "메밀면", "quantity": "1", "unit": "인분"}, {"name": "", "quantity": 1}],
                              "steps": ["면을 삶아요", "  "]})
    assert out["title"] == "들기름 막국수" and out["category"] == "면"   # 목록에 없는 종류는 이름으로 추정
    assert out["servings"] == 20 and out["cook_time_min"] == 20
    assert out["ingredients"] == [{"name": "메밀면", "quantity": 1.0, "unit": "인분"}] and out["steps"] == ["면을 삶아요"]
    # 재료나 순서가 비어도 받아 준다 (사용자가 채우면 됨)
    assert ai.validate_import({"title": "메모만 있는 요리", "steps": ["볶는다"]})["ingredients"] == []
    for bad in ({"not_recipe": True}, {"title": "", "ingredients": [], "steps": []}):
        try:
            ai.validate_import(bad)
            raise AssertionError("NotARecipe 가 나야 함")
        except ai.NotARecipe:
            pass
