"""첫 화면에서 결과 먼저: 추천 조합을 누르면 미리 만든 결과를 기다림 없이, 관리자 '결과 미리 만들기', 첫 화면 버튼 집계"""
from conftest import MIX_ANSWER, login

from app import ai, mix_cache
from app.extensions import db
from app.models import AIDraft, EventStat, GuestAICall, GuestDraft, MixLog, Recipe

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0 (iPhone)"}


def setup(app, make_user, make_recipe):
    a = make_user()
    rice = make_recipe(a, "김치볶음밥")
    side = make_recipe(a, "대파 달걀 볶음", category="구이·찜·볶음",
                       ingredients=(("달걀", 2, "개"), ("대파", 1, "대"), ("김치", 50, "g")))
    return a, rice, side


def warm(app, a_id, b_id):
    with app.app_context():
        a, b = db.session.get(Recipe, a_id), db.session.get(Recipe, b_id)
        mix_cache.put(a, b, "", a.servings, ai.validate_mix(dict(MIX_ANSWER), a.servings))


def events(app):
    with app.app_context():
        return {e.name: e.count for e in db.session.scalars(db.select(EventStat))}


def combo_pair(html):
    board = html.split("오늘의 추천 조합")[1].split("</ul>")[0]
    import re
    m = re.search(r"/mix/quick\?a=(\d+)&amp;b=(\d+)", board)
    return board, int(m.group(1)), int(m.group(2))


def test_guest_combo_opens_ready_result_without_waiting(app, client, make_user, make_recipe):
    setup(app, make_user, make_recipe)
    board, a, b = combo_pair(client.get("/").get_data(as_text=True))
    assert "결과 보기" not in board and "잘 어울려요" in board
    warm(app, a, b)
    board, a2, b2 = combo_pair(client.get("/").get_data(as_text=True))
    assert (a2, b2) == (a, b) and 'class="rm-combo-go">결과 보기' in board and 'rel="nofollow"' in board
    r = client.get(f"/mix/quick?a={a}&b={b}", headers=UA)
    assert r.status_code == 302 and "/ai/try/" in r.headers["Location"]
    page = client.get(r.headers["Location"], headers=UA).get_data(as_text=True)
    assert "버섯 크림 김치볶음밥" in page
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(GuestDraft.id))) == 1
        assert db.session.scalar(db.select(db.func.count(GuestAICall.id))) == 0  # 체험 횟수를 쓰지 않음
        log = db.session.scalars(db.select(MixLog)).one()
        assert log.cached and log.is_guest
    assert events(app)["mix_quick"] == 1


def test_member_combo_ready_result_and_fallbacks(app, client, make_user, make_recipe):
    _, rice, side = setup(app, make_user, make_recipe)
    warm(app, rice, side)
    make_user("eater01", "먹보")
    login(client, "eater01")
    r = client.get(f"/mix/quick?a={rice}&b={side}", headers=UA)
    assert "/ai/drafts/" in r.headers["Location"]
    with app.app_context():
        assert db.session.scalars(db.select(AIDraft)).one().data["title"] == "버섯 크림 김치볶음밥"
    # 반대 순서(결과 없음) → 두 레시피가 골라진 믹스 화면
    r = client.get(f"/mix/quick?a={side}&b={rice}", headers=UA)
    assert r.headers["Location"].endswith(f"/mix?own={side}&other={rice}")
    # 로봇은 결과를 만들지 않고, 비공개·없는 레시피는 믹스 첫 화면으로
    r = app.test_client().get(f"/mix/quick?a={rice}&b={side}", headers={"User-Agent": "Googlebot/2.1"})
    assert r.headers["Location"].endswith(f"/mix?own={rice}&other={side}")
    with app.app_context():
        db.session.get(Recipe, side).is_public = False
        db.session.commit()
    for q in (f"a={rice}&b={side}", f"a={rice}&b=99999", f"a={rice}&b={rice}", ""):
        assert client.get(f"/mix/quick?{q}", headers=UA).headers["Location"].endswith("/mix")
    assert "Disallow: /mix" in client.get("/robots.txt").get_data(as_text=True)


def test_admin_can_prepare_combo_results(app, client, make_user, make_recipe, fake_ai):
    _, rice, side = setup(app, make_user, make_recipe)
    make_user("boss01", "운영자")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    login(client, "boss01")
    html = client.get("/admin/").get_data(as_text=True)
    assert "첫 화면 추천 조합 결과 미리 만들기" in html and "결과 미리 만들기" in html
    import re
    a, b = map(int, re.search(r'name="a" value="(\d+)"><input type="hidden" name="b" value="(\d+)"', html).groups())
    m = fake_ai(MIX_ANSWER)
    r = client.post("/admin/combos/warm", data={"a": a, "b": b}, follow_redirects=True)
    assert "결과를 만들어 뒀어요" in r.get_data(as_text=True) and len(m.prompts) == 1
    assert "준비됨" in client.get("/admin/").get_data(as_text=True)
    client.post("/admin/combos/warm", data={"a": a, "b": b})
    assert len(m.prompts) == 1  # 이미 있으면 AI 를 다시 부르지 않음
    assert client.post("/admin/combos/warm", data={"a": a, "b": a}).status_code == 400
    client.post("/logout")
    make_user("cook02", "요리사")
    login(client, "cook02")
    assert client.post("/admin/combos/warm", data={"a": a, "b": b}).status_code in (403, 404)


def test_home_buttons_are_counted(app, client, make_user, make_recipe):
    setup(app, make_user, make_recipe)
    html = client.get("/").get_data(as_text=True)
    for name in ("home_mix", "home_pantry", "home_combo", "home_more"):  # 믹스 예시 카드는 test_home_mixes 에서
        assert f'data-track="{name}"' in html
    assert "rm-hero-facts" not in html and "주간 믹스 챌린지 <span>준비 중" not in html  # 첫 화면을 가볍게
    for name in ("home_mix", "home_combo", "home_combo"):
        assert client.post(f"/events/{name}", headers=UA).get_json() == {"ok": True}
    assert client.post("/events/home_nope", headers=UA).status_code == 404
    ev = events(app)
    assert ev["home_mix"] == 1 and ev["home_combo"] == 2
    js = client.get("/static/app.js").get_data(as_text=True)
    assert "[data-track]" in js and "keepalive: true" in js
