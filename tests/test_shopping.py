"""장보기 목록: 담기(레시피·AI 결과·직접·다 떨어짐) → 체크하면 보유 재료로 → 되돌리기, 복사·공유 행동 기록"""
import json
import re

import pytest
from conftest import MIX_ANSWER, login

from app.extensions import db
from app.models import AIDraft, EventStat, MixLog, PantryItem, ShoppingItem

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}
JSON = {**UA, "Accept": "application/json"}


@pytest.fixture
def cook(app, client, make_user, make_recipe):
    me = make_user()
    other = make_user("other01", "민수")
    rid = make_recipe(other, "버섯 크림 리소토", servings=2, ingredients=(
        ("밥", 1, "공기"), ("양송이버섯", 100, "g"), ("우유", 200, "ml"), ("소금", 1, "작은술"), ("치즈", 1, "장")))
    rid2 = make_recipe(other, "크림 수프", ingredients=(("우유", 300, "ml"), ("감자", 2, "개")))
    with app.app_context():
        db.session.add(PantryItem(user_id=me, name="밥"))
        db.session.commit()
    login(client)
    return {"me": me, "rid": rid, "rid2": rid2}


def _items(app, user_id):
    with app.app_context():
        return {r.name: r for r in db.session.scalars(db.select(ShoppingItem).where(ShoppingItem.user_id == user_id))}


def _pantry(app, user_id):
    with app.app_context():
        return set(db.session.scalars(db.select(PantryItem.name).where(PantryItem.user_id == user_id)))


def test_add_from_recipe_skips_owned_and_basics_and_scales(app, client, cook):
    r = client.post(f"/shopping/add/recipe/{cook['rid']}", data={"servings": 4}, headers=UA, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "장보기에 3개 담았어요" in html and "이미 가진 재료 1개" in html and "기본 양념 1개" in html
    items = _items(app, cook["me"])
    assert set(items) == {"양송이버섯", "우유", "치즈"}           # 밥(보유)·소금(기본 양념) 제외
    assert items["양송이버섯"].amount == "200g" and items["우유"].amount == "400ml"  # 4인분으로 늘림
    # 다른 레시피에서 같은 재료를 담으면 한 줄로 합친다
    client.post(f"/shopping/add/recipe/{cook['rid2']}", headers=UA)
    milk = _items(app, cook["me"])["우유"]
    assert milk.amount == "700ml" and milk.sources == "버섯 크림 리소토 · 크림 수프"  # 같은 단위는 더한다


def test_check_moves_to_pantry_and_uncheck_undoes(app, client, cook):
    client.post(f"/shopping/add/recipe/{cook['rid']}", headers=UA)
    mush = _items(app, cook["me"])["양송이버섯"]
    data = client.post(f"/shopping/{mush.id}/toggle", headers=JSON).get_json()
    assert data["checked"] and data["moved"] and data["left"] == 2 and "보유 재료에 넣었어요" in data["message"]
    assert "양송이버섯" in _pantry(app, cook["me"])
    data = client.post(f"/shopping/{mush.id}/toggle", headers=JSON).get_json()
    assert not data["checked"] and "양송이버섯" not in _pantry(app, cook["me"])  # 체크 해제하면 되돌림
    # 원래 보유 재료에 있던 것은 체크를 풀어도 보유 재료에서 빼지 않는다
    client.post("/shopping/add", data={"name": "밥"}, headers=UA)
    rice = _items(app, cook["me"])["밥"]
    client.post(f"/shopping/{rice.id}/toggle", headers=JSON)
    client.post(f"/shopping/{rice.id}/toggle", headers=JSON)
    assert "밥" in _pantry(app, cook["me"])


def test_check_all_clear_and_delete(app, client, cook):
    client.post(f"/shopping/add/recipe/{cook['rid']}", headers=UA)
    r = client.post("/shopping/check-all", headers=UA, follow_redirects=True)
    assert "3개를 모두 샀어요. 보유 재료에 3개 넣었어요" in r.get_data(as_text=True)
    assert {"양송이버섯", "우유", "치즈"} <= _pantry(app, cook["me"])
    page = client.get("/shopping").get_data(as_text=True)
    assert "산 것" in page and "살 재료가 없어요" in page
    client.post("/shopping/clear-checked", headers=UA)
    assert _items(app, cook["me"]) == {}
    assert {"양송이버섯", "우유", "치즈"} <= _pantry(app, cook["me"])  # 보유 재료는 그대로
    client.post("/shopping/add", data={"name": "대파", "amount": "1단"}, headers=UA)
    leek = _items(app, cook["me"])["대파"]
    assert leek.amount == "1단"
    client.post(f"/shopping/{leek.id}/delete", headers=UA)
    assert _items(app, cook["me"]) == {}


def test_manual_add_keeps_basics_and_multiple(app, client, cook):
    r = client.post("/shopping/add", data={"name": "소금, 계란, 우유"}, headers=UA, follow_redirects=True)
    assert "장보기에 3개 담았어요" in r.get_data(as_text=True)
    assert set(_items(app, cook["me"])) == {"소금", "계란", "우유"}


def test_used_up_moves_pantry_item_to_shopping(app, client, cook):
    assert "used-up" in client.get("/pantry").get_data(as_text=True)  # 보유 재료마다 🛒 버튼
    with app.app_context():
        pid = db.session.scalar(db.select(PantryItem.id).filter_by(user_id=cook["me"], name="밥"))
    client.post(f"/pantry/saved/{pid}/used-up", headers=UA)
    assert "밥" not in _pantry(app, cook["me"]) and _items(app, cook["me"])["밥"].sources == "다 떨어짐"


def test_add_from_ai_results(app, client, cook, fake_ai):
    fake_ai(MIX_ANSWER)
    own = client.post("/recipes/new", data={"title": "내 김치볶음밥", "category": "밥·덮밥·볶음밥", "servings": 2,
                                            "cook_time_min": 10, "ing_name": ["김치", "밥"], "ing_qty": ["100", "1"],
                                            "ing_unit": ["g", "공기"], "step": ["볶기"], "visibility": "public"})
    own_id = int(re.search(r"/recipes/(\d+)", own.headers["Location"]).group(1))
    r = client.post("/mix", data={"own": own_id, "other": cook["rid"], "goal": "", "servings": 2}, headers=UA)
    draft_id = int(re.search(r"/ai/drafts/(\d+)", r.headers["Location"]).group(1))
    client.post(f"/shopping/add/draft/{draft_id}", headers=UA)
    assert _items(app, cook["me"])  # 결과 재료 중 없는 것
    with app.app_context():
        assert db.session.scalar(db.select(MixLog.shopped).where(MixLog.draft_id == draft_id)) is True
        # 보유 재료 맞춤 결과는 '사야 할 재료'만 담는다
        d = AIDraft(user_id=cook["me"], kind="ai_pantry", sources="[]", goal="보유 재료: 밥",
                    payload=json.dumps({"title": "맞춤", "still_needed": [{"name": "버터", "quantity": 10, "unit": "g"}],
                                        "ingredients": [{"name": "고등어", "quantity": 1, "unit": "마리"}]}))
        db.session.add(d)
        db.session.commit()
        pantry_draft = d.id
    client.post(f"/shopping/add/draft/{pantry_draft}", headers=UA)
    items = _items(app, cook["me"])
    assert items["버터"].amount == "10g" and "고등어" not in items


def test_shopping_is_private_and_needs_login(app, client, cook, make_user):
    client.post("/shopping/add", data={"name": "대파"}, headers=UA)
    leek = _items(app, cook["me"])["대파"]
    client.post("/logout")
    assert client.get("/shopping").status_code == 302
    assert client.post(f"/shopping/add/recipe/{cook['rid']}").status_code == 302
    login(client, "other01")
    assert client.post(f"/shopping/{leek.id}/toggle").status_code == 404
    assert client.post(f"/shopping/{leek.id}/delete").status_code == 404


def test_page_copy_share_and_client_events(app, client, cook):
    client.post(f"/shopping/add/recipe/{cook['rid']}", headers=UA)
    page = client.get("/shopping").get_data(as_text=True)
    assert 'data-shop-copy="todo"' in page and 'data-shop-copy="all"' in page and "data-shop-share" in page
    assert 'id="share-dialog"' in page and 'name="csrf-token"' in page
    assert 'data-name="양송이버섯" data-amount="100g" data-sources="버섯 크림 리소토"' in page
    assert client.post("/events/shop_copy", headers=UA).get_json() == {"ok": True}
    assert client.post("/events/mix_save", headers=UA).status_code == 404  # 서버가 직접 세는 건 브라우저가 못 보냄
    with app.app_context():
        counts = {e.name: e.count for e in db.session.scalars(db.select(EventStat))}
    assert counts["shop_add"] == 3 and counts["shop_copy"] == 1
    # 레시피 화면의 담기 버튼은 인분 숨김 칸과 함께
    detail = client.get(f"/recipes/{cook['rid']}").get_data(as_text=True)
    assert f'action="/shopping/add/recipe/{cook["rid"]}"' in detail and "data-servings-sync" in detail


def test_merge_amount_sums_same_units():
    from app.shopping import merge_amount
    assert merge_amount("100g", "50g") == "150g"
    assert merge_amount("3공기", "3공기") == "6공기"          # 같은 양이 두 번이어도 더한다
    assert merge_amount("400ml", "1컵") == "400ml + 1컵"
    assert merge_amount("400ml + 1컵", "1컵") == "400ml + 2컵"
    assert merge_amount("약간", "약간") == "약간" and merge_amount("", "2개") == "2개" and merge_amount("200g", "") == "200g"


def test_clear_all_keeps_pantry(app, client, make_user):
    """전체 삭제는 내 장보기 목록만 비우고, 보유 재료로 옮겨진 재료와 다른 사람 목록은 그대로 둔다."""
    uid = make_user("cook01")
    other = make_user("cook02", nickname="다른사람")
    login(client)
    client.post("/shopping/add", data={"name": "우유"}, headers=UA)
    client.post("/shopping/add", data={"name": "달걀"}, headers=UA)
    with app.app_context():
        first = db.session.scalars(db.select(ShoppingItem).where(ShoppingItem.user_id == uid)).first()
        db.session.add(ShoppingItem(user_id=other, key="버터", name="버터"))
        db.session.commit()
        first_id = first.id
    client.post(f"/shopping/{first_id}/toggle", headers=UA)  # 하나는 샀어요 → 보유 재료로
    page = client.get("/shopping", headers=UA).get_data(as_text=True)
    assert "목록 전체 삭제" in page and "2개를 모두 지울까요" in page
    res = client.post("/shopping/clear-all", headers=UA, follow_redirects=True)
    assert "장보기 목록 2개를 모두 지웠어요" in res.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(ShoppingItem).where(ShoppingItem.user_id == uid)) == 0
        assert db.session.scalar(db.select(db.func.count()).select_from(ShoppingItem).where(ShoppingItem.user_id == other)) == 1
        assert db.session.scalar(db.select(db.func.count()).select_from(PantryItem).where(PantryItem.user_id == uid)) == 1
    assert "목록 전체 삭제" not in client.get("/shopping", headers=UA).get_data(as_text=True)  # 빈 목록에는 버튼이 없다
