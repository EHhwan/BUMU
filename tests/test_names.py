"""요리 이름: 결과 화면에서 이름 바로 바꾸기, AI 가 원본과 같은 이름을 짓지 않게, 같은 요리의 두 버전 안내,
등록할 때 같은 이름 안내"""
import re

import pytest
from conftest import MIX_ANSWER, login

from app import ai
from app.extensions import db
from app.models import MixLog, Recipe
from app.pairing import pair_score, partners, same_dish

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}


@pytest.fixture
def two(app, client, make_user, make_recipe):
    me = make_user()
    other = make_user("other01", "민수")
    own = make_recipe(me, "된장찌개", category="국·탕·찌개", ingredients=(("된장", 2, "큰술"), ("두부", 1, "모"), ("애호박", 0.5, "개")))
    theirs = make_recipe(other, "차돌 된장찌개", category="국·탕·찌개",
                         ingredients=(("된장", 2, "큰술"), ("차돌박이", 150, "g"), ("두부", 1, "모")))
    rice = make_recipe(other, "김치볶음밥")
    login(client)
    return {"me": me, "own": own, "theirs": theirs, "rice": rice}


def _mix(client, fake_ai, a, b, answer=MIX_ANSWER):
    fake_ai(answer)
    r = client.post("/mix", data={"own": a, "other": b, "goal": "", "servings": 2}, headers=UA)
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    return int(re.search(r"/ai/drafts/(\d+)", r.headers["Location"]).group(1))


# ---------- 1. 결과 화면에서 이름 바꾸기 ----------
def test_rename_on_result_page(app, client, two, fake_ai):
    did = _mix(client, fake_ai, two["own"], two["rice"])
    html = client.get(f"/ai/drafts/{did}", headers=UA).get_data(as_text=True)
    assert "data-title-open" in html and 'form="rm-draft-save"' in html and 'id="rm-draft-save"' in html
    r = client.post(f"/ai/drafts/{did}/save", data={"title": "  우리집   크림 김치볶음밥 "}, headers=UA)
    assert r.status_code == 302
    with app.app_context():
        recipe = db.session.scalars(db.select(Recipe).where(Recipe.origin == "ai_mix")).one()
        log = db.session.scalars(db.select(MixLog)).one()
        assert recipe.title == "우리집 크림 김치볶음밥"
        assert (log.result_title, log.saved_title) == (MIX_ANSWER["title"], "우리집 크림 김치볶음밥")
    # 저장한 결과에는 이름 바꾸기 버튼이 없다
    assert "data-title-open" not in client.get(f"/ai/drafts/{did}", headers=UA).get_data(as_text=True)


def test_rename_empty_keeps_ai_title_and_too_long_is_rejected(app, client, two, fake_ai):
    did = _mix(client, fake_ai, two["own"], two["rice"])
    r = client.post(f"/ai/drafts/{did}/save", data={"title": "가" * 61}, headers=UA, follow_redirects=True)
    assert "60자까지" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Recipe.id)).where(Recipe.origin == "ai_mix")) == 0
    client.post(f"/ai/drafts/{did}/save", data={"title": "   "}, headers=UA)
    with app.app_context():
        assert db.session.scalars(db.select(Recipe.title).where(Recipe.origin == "ai_mix")).one() == MIX_ANSWER["title"]


def test_edit_before_save_carries_renamed_title(client, two, fake_ai):
    did = _mix(client, fake_ai, two["own"], two["rice"])
    html = client.get(f"/recipes/new?draft={did}&title=내가 지은 이름", headers=UA).get_data(as_text=True)
    assert 'value="내가 지은 이름"' in html


# ---------- 2. AI 가 원본과 같은 이름을 짓지 않게 ----------
def test_distinct_title():
    base = {"title": "된장찌개", "ingredients": [{"name": "차돌박이"}, {"name": "소금"}, {"name": "된장"}],
            "changes": [{"type": "add", "item": "소금"}, {"type": "remove", "item": "애호박"},
                        {"type": "add", "item": "차돌박이 150g"}]}
    assert ai.distinct_title(base, "된장찌개", "차돌 된장찌개") == "차돌박이 된장찌개"
    assert ai.distinct_title({**base, "changes": []}, "된장 찌개", "x") == "버무린 된장찌개"  # 띄어쓰기만 다른 것도 같은 이름
    assert ai.distinct_title({**base, "title": "차돌 듬뿍 된장찌개"}, "된장찌개", "차돌 된장찌개") == "차돌 듬뿍 된장찌개"


def test_mix_prompt_names_rule_and_same_dish_note(app, two):
    with app.app_context():
        own, theirs, rice = (db.session.get(Recipe, two[k]) for k in ("own", "theirs", "rice"))
        same = ai.mix_prompt(own, theirs, "", 2)
        diff = ai.mix_prompt(own, rice, "", 2)
    assert "원본 A·B 의 이름과 똑같이 짓지 마" in same and "원본 A·B 의 이름과 똑같이 짓지 마" in diff
    assert "같은 요리의 다른 버전" in same and "같은 요리의 다른 버전" not in diff


def test_mix_result_with_original_name_is_renamed(app, client, two, fake_ai):
    answer = {**MIX_ANSWER, "title": "된장찌개",
              "ingredients": MIX_ANSWER["ingredients"] + [{"name": "차돌박이", "quantity": 150, "unit": "g"}],
              "changes": [{"type": "add", "item": "차돌박이", "basis": "A", "before": "", "after": "150g", "reason": "감칠맛"}]}
    did = _mix(client, fake_ai, two["own"], two["theirs"], answer)
    html = client.get(f"/ai/drafts/{did}", headers=UA).get_data(as_text=True)
    assert "<h1 data-title-text>차돌박이 된장찌개</h1>" in html


# ---------- 3. 같은 요리의 두 버전 ----------
def test_same_dish_pair(app, client, two, fake_ai):
    assert same_dish("된장찌개", "차돌 된장찌개") and same_dish("김치 볶음밥", "김치볶음밥")
    assert not same_dish("된장찌개", "김치볶음밥") and not same_dish("", "김치볶음밥")
    with app.app_context():
        own, theirs, rice = (db.session.get(Recipe, two[k]) for k in ("own", "theirs", "rice"))
        p = pair_score(own, theirs)
        assert p["same"] and p["level"] == "same" and p["label"] == "같은 요리의 두 버전"
        assert not pair_score(own, rice)["same"]
        top, scores = partners(own, [theirs, rice])
        assert [r.id for r, _ in top] == [rice.id] and theirs.id not in scores  # 같은 요리는 '짝꿍'에서 뺀다
    data = client.get(f"/mix/pairing?a={two['own']}&b={two['theirs']}").get_json()
    assert data["pair"]["same"] is True
    html = client.get(f"/mix?own={two['own']}&other={two['theirs']}", headers=UA).get_data(as_text=True)
    assert "같은 요리의 두 버전" in html and 'class="rm-match-meter' not in html
    did = _mix(client, fake_ai, two["own"], two["theirs"])
    assert "같은 요리의 두 버전" in client.get(f"/ai/drafts/{did}", headers=UA).get_data(as_text=True)
    with app.app_context():
        assert db.session.scalars(db.select(MixLog.predicted)).one() is None  # 궁합 보정 데이터에 섞지 않는다


# ---------- 4. 등록할 때 같은 이름 안내 ----------
def test_title_check(app, client, two, make_recipe):
    make_recipe(two["me"], "김치 볶음밥", public=False)
    r = client.get("/recipes/title-check?title=된장찌개").get_json()
    assert r["same"] == 0 and r["mine"][0]["title"] == "된장찌개"  # 내 것은 mine, 남의 공개 레시피 수는 same
    r = client.get("/recipes/title-check?title=김치볶음밥").get_json()
    assert r["same"] == 1 and r["mine"][0]["title"] == "김치 볶음밥"  # 띄어쓰기 무시
    r = client.get(f"/recipes/title-check?title=된장찌개&id={two['own']}").get_json()
    assert r["mine"] == []  # 수정 중인 자기 레시피는 빼고
    assert client.get("/recipes/title-check?title=된").get_json() == {"same": 0, "mine": []}
    page = client.get("/recipes/new", headers=UA).get_data(as_text=True)
    assert 'data-title-check="/recipes/title-check"' in page and 'id="title-hint"' in page
    client.post("/logout")
    assert client.get("/recipes/title-check?title=된장찌개").status_code in (302, 401)


def test_stats_show_renames(app, client, make_user, make_recipe, fake_ai):
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    boss = make_user("boss01", "운영자")
    other = make_user("other01", "민수")
    a = make_recipe(boss, "된장찌개", category="국·탕·찌개")
    b = make_recipe(other, "김치볶음밥")
    login(client, "boss01")
    did = _mix(client, fake_ai, a, b)
    client.post(f"/ai/drafts/{did}/save", data={"title": "바꾼 이름"}, headers=UA)
    html = client.get("/stats", headers=UA).get_data(as_text=True)
    assert "사용자가 바꾼 이름" in html and "바꾼 이름" in html and "이름 바꿈 100%" in html
