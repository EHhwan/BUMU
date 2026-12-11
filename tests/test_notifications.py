"""'내 레시피가 섞였어요' 알림과 믹스 계보"""
from app.extensions import db
from app.models import Notification, Recipe, RecipeSource
from conftest import login

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}


def mix(app, make_recipe, author, title, *sources, public=False):
    rid = make_recipe(author, title, origin="ai_mix", public=public)
    with app.app_context():
        for i, src in enumerate(sources, start=1):
            s = db.session.get(Recipe, src)
            db.session.add(RecipeSource(recipe_id=rid, position=i, source_recipe_id=src, source_title=s.title,
                                        source_author=s.author.nickname))
        db.session.commit()
    return rid


def notes(app, user_id):
    with app.app_context():
        return [(n.recipe_id, n.source_recipe_id, n.read_at is None)
                for n in db.session.scalars(db.select(Notification).where(Notification.user_id == user_id))]


def test_notify_when_mix_becomes_public(app, client, make_user, make_recipe):
    alice = make_user("alice01", "앨리스")
    bob = make_user("bob01", "밥")
    a = make_recipe(alice, "앨리스 된장찌개")
    b_own = make_recipe(bob, "밥의 김치볶음밥")
    m = mix(app, make_recipe, bob, "된장 김치볶음밥", b_own, a)
    login(client, "bob01")
    client.post(f"/recipes/{m}/visibility", headers=UA)       # 공개 → 앨리스에게만 (자기 레시피는 알리지 않음)
    assert notes(app, alice) == [(m, a, True)] and notes(app, bob) == []
    client.post(f"/recipes/{m}/visibility", headers=UA)       # 비공개 → 알림 목록에서 숨김
    client.post(f"/recipes/{m}/visibility", headers=UA)       # 다시 공개해도 두 번 알리지 않음
    assert len(notes(app, alice)) == 1
    client.post("/logout")
    login(client, "alice01")
    html = client.get("/", headers=UA).get_data(as_text=True)
    assert 'class="rm-bell-count">1<' in html and "알림 1개 새 소식" in html
    page = client.get("/notifications", headers=UA).get_data(as_text=True)
    assert "밥</b>님이 내 레시피" in page and "앨리스 된장찌개를</a> 섞어" in page and "된장 김치볶음밥을</a> 만들었어요" in page and "새 소식" in page
    assert notes(app, alice) == [(m, a, False)]  # 열어 보면 읽음
    assert "rm-bell-count" not in client.get("/", headers=UA).get_data(as_text=True)
    with app.app_context():
        db.session.get(Recipe, m).is_public = False
        db.session.commit()
    assert "된장 김치볶음밥" not in client.get("/notifications", headers=UA).get_data(as_text=True)


def test_notify_on_edit_and_draft_save_public(app, client, make_user, make_recipe):
    alice = make_user("alice01", "앨리스")
    bob = make_user("bob01", "밥")
    a = make_recipe(alice, "앨리스 된장찌개")
    m = mix(app, make_recipe, bob, "된장 비빔밥", a)
    login(client, "bob01")
    data = {"title": "된장 비빔밥", "description": "", "category": "밥·덮밥·볶음밥", "servings": "2", "cook_time_min": "15",
            "visibility": "public", "ing_name": ["밥"], "ing_qty": ["1"], "ing_unit": ["공기"], "step": ["섞어요"], "step_photo": [""]}
    client.post(f"/recipes/{m}/edit", data=data, headers=UA)  # 수정하면서 공개로
    assert notes(app, alice) == [(m, a, True)]


def test_mixed_list_and_lineage(app, client, make_user, make_recipe):
    alice = make_user("alice01", "앨리스")
    bob = make_user("bob01", "밥")
    a = make_recipe(alice, "앨리스 된장찌개")
    b = make_recipe(bob, "밥의 김치볶음밥")
    c = make_recipe(bob, "밥의 계란말이")
    m1 = mix(app, make_recipe, bob, "된장 김치볶음밥", b, a, public=True)
    m2 = mix(app, make_recipe, bob, "된장 김치 계란밥", m1, c, public=True)   # 믹스의 믹스
    mix(app, make_recipe, bob, "비밀 믹스", a, c)                              # 비공개는 남에게 안 보임
    html = client.get(f"/recipes/{a}", headers=UA).get_data(as_text=True)
    assert "이 레시피로 만든 믹스" in html and 'rm-count-pill">1<' in html and "된장 김치볶음밥" in html and "비밀 믹스" not in html
    assert "＋ 밥의 김치볶음밥" in html
    deep = client.get(f"/recipes/{m2}", headers=UA).get_data(as_text=True)
    tree = deep.split('aria-label="믹스 계보"')[1].split("</div>")[0]
    assert "된장 김치볶음밥" in tree and "앨리스 된장찌개" in tree and "밥의 김치볶음밥" in tree and "AI 믹스" in tree
    assert 'aria-label="믹스 계보"' not in client.get(f"/recipes/{m1}", headers=UA).get_data(as_text=True)  # 1대만이면 원본 출처로 충분
    login(client, "bob01")
    assert "비밀 믹스" in client.get(f"/recipes/{a}", headers=UA).get_data(as_text=True)  # 내 비공개 믹스는 나에게 보인다


def test_notifications_need_login(client):
    assert client.get("/notifications").status_code == 302


def test_eul_particle():
    from app.notifications import eul
    assert eul("김치볶음밥") == "김치볶음밥을" and eul("된장찌개") == "된장찌개를" and eul("BLT") == "BLT을(를)"


def test_bell_peek_popup(app, client, make_user, make_recipe):
    alice = make_user("alice01", "앨리스")
    bob = make_user("bob01", "밥")
    a = make_recipe(alice, "앨리스 된장찌개")
    m = mix(app, make_recipe, bob, "된장 김치볶음밥", a)
    with app.app_context():
        db.session.add(Notification(user_id=alice, kind="mixed", recipe_id=m, source_recipe_id=a))
        db.session.get(Recipe, m).is_public = True
        db.session.commit()
    login(client, "alice01")
    home = client.get("/", headers=UA).get_data(as_text=True)
    assert 'data-bell="/notifications/peek"' in home and 'id="rm-bell-pop"' in home
    pop = client.get("/notifications/peek", headers=UA).get_data(as_text=True)
    assert "된장 김치볶음밥을" in pop and "새 소식" in pop
    assert 'href="/notifications">전체보기' in pop and "_blank" not in pop  # 전체보기는 같은 탭에서 알림 페이지로
    assert notes(app, alice) == [(m, a, True)]  # 팝업을 불러오기만 해서는 읽음이 아니다
    r = client.post("/notifications/read-all", headers={**UA, "Accept": "application/json"})
    assert r.get_json() == {"unread": 0} and notes(app, alice) == [(m, a, False)]
