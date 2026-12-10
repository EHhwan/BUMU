"""예상 궁합(코드 계산)과 같은 조합 결과 저장"""
from types import SimpleNamespace as N

import pytest
from conftest import MIX_ANSWER, login

from app import pairing
from app.extensions import db
from app.models import GuestAICall, MixCache


def R(i, title, category, ings):
    return N(id=i, title=title, category=category, ingredients=[N(name=x) for x in ings])


KIMCHI = R(1, "김치볶음밥", "밥·덮밥·볶음밥", ["밥", "김치", "대파", "식용유", "간장"])
EGG = R(2, "대파 달걀 덮밥", "밥·덮밥·볶음밥", ["밥", "달걀", "대파", "간장", "식용유"])
RISOTTO = R(3, "버섯 크림 리소토", "밥·덮밥·볶음밥", ["밥", "버섯", "우유", "치즈", "소금"])
NOODLE = R(4, "들기름 비빔국수", "면", ["국수", "들기름", "간장", "김"])
SOUP = R(5, "감자 양파 수프", "국·탕·찌개", ["감자", "양파", "우유", "버터", "소금"])
MUFFIN = R(7, "초코 머핀", "간식·디저트", ["밀가루", "초콜릿", "설탕", "버터"])
STEW = R(8, "김치찌개", "국·탕·찌개", ["김치", "돼지고기", "두부", "대파", "고춧가루"])


@pytest.mark.parametrize("a,b,level", [(KIMCHI, EGG, "good"), (KIMCHI, RISOTTO, "good"), (NOODLE, SOUP, "try"),
                                       (MUFFIN, STEW, "bold")])
def test_levels(a, b, level):
    assert pairing.pair_score(a, b)["level"] == level


def test_reasons_and_symmetry():
    r = pairing.pair_score(KIMCHI, EGG)
    assert r["score"] == pairing.pair_score(EGG, KIMCHI)["score"]   # 순서와 상관없이 같은 점수
    assert "둘 다 밥·덮밥·볶음밥 요리예요" in r["reasons"] and any("대파" in x and "겹쳐요" in x for x in r["reasons"])
    bold = pairing.pair_score(MUFFIN, STEW)
    assert bold["reasons"][0] == "디저트와 식사 요리라 어울리기 어려워요"
    assert not any("크림" in x for x in bold["reasons"])            # 디저트와 식사는 맛 보완을 따지지 않음
    assert pairing.pair_score(KIMCHI, KIMCHI) is None
    assert 5 <= bold["score"] <= 98


def test_partners_best_first():
    top, scores = pairing.partners(KIMCHI, [EGG, RISOTTO, NOODLE, MUFFIN, KIMCHI])
    assert [r.title for r, _ in top][:2] == ["버섯 크림 리소토", "대파 달걀 덮밥"] and KIMCHI.id not in scores
    assert scores[MUFFIN.id] < scores[NOODLE.id] < scores[EGG.id]


# ---------- 화면과 API ----------
@pytest.fixture
def pool(make_user, make_recipe):
    a = make_user("cook01", "요리왕")
    b = make_user("other01", "민수")
    return {"kimchi": make_recipe(a, "김치볶음밥", ingredients=(("밥", 2, "공기"), ("김치", 200, "g"), ("대파", 0.5, "대"))),
            "egg": make_recipe(b, "대파 달걀 덮밥", ingredients=(("밥", 2, "공기"), ("달걀", 3, "개"), ("대파", 1, "대"))),
            "muffin": make_recipe(b, "초코 머핀", category="간식·디저트",
                                  ingredients=(("밀가루", 100, "g"), ("초콜릿", 50, "g"), ("설탕", 2, "큰술"))),
            "secret": make_recipe(b, "비공개", public=False)}


def test_mix_page_shows_pairing_and_partners(client, pool):
    html = client.get(f"/mix?own={pool['kimchi']}&other={pool['egg']}").get_data(as_text=True)
    assert "예상 궁합" in html and "잘 어울려요" in html and "잘 맞는 짝꿍" in html
    assert 'class="rm-score-badge good"' in html and 'class="rm-option-thumb"' in html and "data-progress" in html


def test_pairing_api(client, pool):
    data = client.get(f"/mix/pairing?a={pool['kimchi']}&b={pool['muffin']}").get_json()
    assert data["pair"]["level"] == "bold" and data["partners"][0]["title"] == "대파 달걀 덮밥"
    assert str(pool["egg"]) in data["scores"] and str(pool["secret"]) not in data["scores"]
    assert client.get(f"/mix/pairing?a={pool['secret']}").status_code == 404   # 남의 비공개 레시피는 안 됨
    assert client.get("/mix/pairing?a=99999").status_code == 404
    assert client.get(f"/mix/pairing?a={pool['kimchi']}").get_json()["pair"] is None


# ---------- 같은 조합 결과 저장 ----------
def test_same_combo_reuses_result_without_ai(app, client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    login(client)
    data = {"own": pool["kimchi"], "other": pool["egg"], "goal": "한 그릇으로", "servings": 2}
    first = client.post("/mix", data=data)
    second = client.post("/mix", data={**data, "goal": "  한   그릇으로 "})   # 띄어쓰기만 다르면 같은 목표
    assert first.status_code == second.status_code == 302 and first.headers["Location"] != second.headers["Location"]
    assert len(m.prompts) == 1                                                # AI 는 한 번만
    assert "바로 불러왔어요" in client.get(second.headers["Location"]).get_data(as_text=True)
    client.post("/mix", data={**data, "servings": 3})                         # 인분이 다르면 새로
    client.post("/mix", data={**data, "goal": "매콤하게"})                    # 목표가 다르면 새로
    assert len(m.prompts) == 3
    with app.app_context():
        assert db.session.scalar(db.select(db.func.sum(MixCache.hits))) == 1


def test_edit_invalidates_cache(app, client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    login(client)
    data = {"own": pool["kimchi"], "other": pool["egg"], "servings": 2}
    client.post("/mix", data=data)
    client.post(f"/recipes/{pool['kimchi']}/edit", data={"title": "김치볶음밥 2", "description": "", "category": "밥·덮밥·볶음밥",
                "servings": 2, "cook_time_min": 20, "ing_name": ["밥"], "ing_qty": ["2"],
                "ing_unit": ["공기"], "step": ["볶는다"], "visibility": "public"})
    client.post("/mix", data=data)
    assert len(m.prompts) == 2   # 원본을 고치면 새로 만든다


def test_guest_cache_hit_does_not_use_daily_try(app, client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    data = {"own": pool["kimchi"], "other": pool["egg"], "goal": "한 그릇", "servings": 2}
    for _ in range(5):
        assert client.post("/mix", data=data).status_code == 302
    assert len(m.prompts) == 1
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(GuestAICall.id))) == 1   # 체험 1번만 씀


def test_cache_key_depends_on_order_and_versions():
    from datetime import datetime
    from app.mix_cache import cache_key
    a = N(id=1, updated_at=datetime(2026, 12, 1))
    b = N(id=2, updated_at=datetime(2026, 12, 1))
    assert cache_key(a, b, "목표", 2) == cache_key(a, b, " 목표 ", 2)
    assert cache_key(a, b, "목표", 2) != cache_key(b, a, "목표", 2)          # A·B 순서가 다르면 다른 결과
    assert cache_key(a, b, "목표", 2) != cache_key(N(id=1, updated_at=datetime(2026, 12, 2)), b, "목표", 2)
