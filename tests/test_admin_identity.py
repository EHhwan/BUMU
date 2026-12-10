"""관리자 계정 표시: 관리자가 올린 AI 레시피는 '버무'로, 운영자처럼 보이는 닉네임은 가입 불가"""
import json
import re

from app.extensions import db
from app.models import Recipe, RecipeSource


def make_ai(app, make_recipe, author, title="버섯 크림 김치볶음밥", origin="ai_mix"):
    rid = make_recipe(author, title=title, origin=origin)
    return rid


def test_admin_ai_recipes_show_house_name(app, client, make_user, make_recipe):
    boss = make_user("xoghks3272", "관리자")
    other = make_user("cook02", "맛탐험가")
    app.config["ADMIN_USERNAMES"] = {"xoghks3272"}
    ai_id = make_ai(app, make_recipe, boss)
    own_id = make_recipe(boss, title="관리자가 직접 쓴 레시피")       # 직접 쓴 레시피는 닉네임 그대로
    their_ai = make_ai(app, make_recipe, other, title="다른 사람 AI 믹스")  # 다른 사람 AI 레시피도 닉네임 그대로

    detail = client.get(f"/recipes/{ai_id}").get_data(as_text=True)
    assert '<span class="rm-meta-author">버무</span>' in detail and "관리자" not in detail.split("<footer")[0].split('class="rm-reviews"')[0]
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', detail, re.S).group(1))
    assert ld["author"] == {"@type": "Organization", "name": "버무"}
    html = client.get("/recipes").get_data(as_text=True) + client.get("/recipes?source=ai").get_data(as_text=True)  # 회원·AI 칸
    cards = dict(re.findall(r'<h3><a href="/recipes/(\d+)">[^<]+</a></h3>.*?<div class="rm-author">(?:<a [^>]*>)?([^<]+)(?:</a>)?</div>', html, re.S))
    assert cards[str(ai_id)] == "버무"
    assert cards[str(own_id)] == "관리자" and cards[str(their_ai)] == "맛탐험가"


def test_house_name_flows_into_new_mix_sources(app, client, make_user, make_recipe, fake_ai):
    from conftest import MIX_ANSWER, login
    boss = make_user("xoghks3272", "관리자")
    make_user("cook02", "맛탐험가")
    app.config["ADMIN_USERNAMES"] = {"xoghks3272"}
    ai_id = make_ai(app, make_recipe, boss)
    mine = make_recipe(2, title="내 레시피")
    fake_ai(MIX_ANSWER)
    login(client, "cook02")
    r = client.post("/mix", data={"own": mine, "other": ai_id, "servings": 2})
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "버섯 크림 김치볶음밥 · 버무" in page and "관리자" not in page.split("<footer")[0]
    # 이미 저장된 출처도 원본이 남아 있으면 지금 기준으로 보여 준다
    with app.app_context():
        r2 = make_recipe(2, title="예전 믹스", origin="ai_mix")
        rec = db.session.get(Recipe, r2)
        rec.sources = [RecipeSource(position=1, source_recipe_id=ai_id, source_title="버섯 크림 김치볶음밥", source_author="관리자")]
        db.session.commit()
    detail = client.get(f"/recipes/{r2}").get_data(as_text=True)
    assert "버섯 크림 김치볶음밥</a> · 버무" in detail


def test_reserved_nicknames_rejected(client):
    for nick in ("관리자", "운 영 자", "ADMIN", "버무", "BUMU", "레시피 믹스", "식품의약품안전처"):
        r = client.post("/register", data={"username": "newbie01", "nickname": nick, "password": "password123",
                                           "password2": "password123", "agree": "y"})
        assert r.status_code == 400 and "쓸 수 없는 닉네임" in r.get_data(as_text=True), nick
    r = client.post("/register", data={"username": "newbie01", "nickname": "요리초보", "password": "password123",
                                       "password2": "password123", "agree": "y"})
    assert r.status_code == 302
