"""seed_mixes.py: 첫 화면 '인기 믹스 레시피'를 채우는 스크립트 (가짜 Gemini)"""
import seed_mixes
from conftest import MIX_ANSWER

from app.extensions import db
from app.models import Recipe


def setup_recipes(make_user, make_recipe):
    me = make_user("boss01", "운영자")
    other = make_user("other01", "민수")
    for t in ("김치볶음밥", "버섯 크림 리소토", "대파 달걀 덮밥"):
        make_recipe(other, t)
    make_recipe(other, "비공개 감자 양파 수프", public=False)
    return me


def test_preview_does_not_call_ai(app, make_user, make_recipe, fake_ai):
    setup_recipes(make_user, make_recipe)
    m = fake_ai(MIX_ANSWER)
    lines = []
    assert seed_mixes.seed(app, "boss01", out=lines.append) == []
    text = "\n".join(lines)
    assert "김치볶음밥  +  버섯 크림 리소토" in text and "김치볶음밥  +  대파 달걀 덮밥" in text
    assert "원본을 찾지 못해 건너뛴 조합" in text and "감자 양파 수프" in text  # 비공개 레시피는 쓰지 않는다
    assert m.prompts == []


def test_run_creates_public_mixes_with_sources_and_is_rerunnable(app, client, make_user, make_recipe, fake_ai):
    setup_recipes(make_user, make_recipe)
    fake_ai(MIX_ANSWER)
    made = seed_mixes.seed(app, "boss01", run=True, public=True, delay=0, out=lambda *_: None)
    assert len(made) == 2
    with app.app_context():
        recipes = [db.session.get(Recipe, rid) for rid in made]
        assert all(r.origin == "ai_mix" and r.is_public and r.author.username == "boss01" for r in recipes)
        assert [s.source_title for s in recipes[0].sources] == ["김치볶음밥", "버섯 크림 리소토"]
    # 다시 실행하면 이미 만든 조합은 건너뛴다
    assert seed_mixes.seed(app, "boss01", run=True, public=True, delay=0, out=lambda *_: None) == []
    # 첫 화면 '인기 믹스 레시피'에 나온다
    html = client.get("/").get_data(as_text=True)
    assert "인기 믹스 레시피" in html and "김치볶음밥 <b aria-hidden=\"true\">+</b> 버섯 크림 리소토" in html


def test_unknown_author(app, fake_ai):
    lines = []
    assert seed_mixes.seed(app, "nobody", out=lines.append) is None
    assert "찾지 못했어요" in lines[0]


def test_stops_on_quota(app, make_user, make_recipe, fake_ai):
    setup_recipes(make_user, make_recipe)
    m = fake_ai(exc=RuntimeError("429 Resource exhausted"))
    lines = []
    assert seed_mixes.seed(app, "boss01", run=True, delay=0, out=lines.append) == []
    assert len(m.prompts) == 1 and any("한도" in line for line in lines)
