"""로그인하지 않은 AI 믹스 체험: 결과 보기, 하루 횟수 제한, 저장할 때 로그인 → 결과 이어 가기"""
from datetime import timedelta

import pytest
from conftest import MIX_ANSWER, login

from app import ai, guest
from app.extensions import db
from app.models import AIDraft, GuestAICall, GuestDraft, Recipe, utcnow


@pytest.fixture
def pool(make_user, make_recipe):
    a = make_user("cook01", "요리왕")
    b = make_user("other01", "민수")
    return {"kimchi": make_recipe(a, "김치볶음밥"),
            "risotto": make_recipe(b, "버섯 크림 리소토", ingredients=(("버섯", 100, "g"), ("우유", 200, "ml"))),
            "secret": make_recipe(b, "비공개 레시피", public=False)}


_n = iter(range(10**6))


def try_mix(client, a, b, goal=None, **headers):
    """목표를 매번 다르게 해서 보낸다 (같은 조합은 저장된 결과를 바로 써서 AI·체험 횟수를 쓰지 않으므로)"""
    goal = goal if goal is not None else f"한 그릇으로 {next(_n)}"
    return client.post("/mix", data={"own": a, "other": b, "goal": goal, "servings": 2},
                       environ_base={"REMOTE_ADDR": headers.get("ip", "10.0.0.1")})


def test_guest_sees_mix_page_with_public_recipes_only(client, pool):
    html = client.get("/mix").get_data(as_text=True)
    assert "로그인 없이 체험해 보세요" in html and "오늘 남은 체험 <b>3</b>/3번" in html
    assert "레시피 A" in html and "레시피 B" in html
    assert "김치볶음밥" in html and "버섯 크림 리소토" in html and "비공개 레시피" not in html


def test_guest_can_mix_and_see_result_and_compare(client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    r = try_mix(client, pool["kimchi"], pool["risotto"])
    assert r.status_code == 302 and "/ai/try/" in r.headers["Location"] and "t=" in r.headers["Location"]
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "버섯 크림 김치볶음밥" in page and "로그인 없이 만든 체험 결과" in page
    assert "로그인하고 저장" in page and "가입하고 저장" in page
    assert "mix.draft_save" not in page and "/save" not in page  # 저장 버튼은 로그인한 뒤에
    compare = client.get(r.headers["Location"].replace("?t=", "/compare?t=")).get_data(as_text=True)
    assert "질어짐 방지" in compare and "로그인하고 저장" in compare
    assert len(m.prompts) == 1 and "김치볶음밥" in m.prompts[0]


def test_guest_result_needs_secret_token(client, pool, fake_ai):
    fake_ai(MIX_ANSWER)
    loc = try_mix(client, pool["kimchi"], pool["risotto"]).headers["Location"]
    gid = loc.split("/ai/try/")[1].split("?")[0]
    assert client.get(f"/ai/try/{gid}").status_code == 404
    assert client.get(f"/ai/try/{gid}?t=wrong").status_code == 404
    assert client.get(f"/ai/try/{gid}/compare?t=wrong").status_code == 404


def test_guest_cannot_pick_private_or_same_recipe(app, client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    assert try_mix(client, pool["kimchi"], pool["secret"]).status_code == 400
    assert try_mix(client, pool["kimchi"], pool["kimchi"]).status_code == 400
    assert m.prompts == []
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(GuestAICall.id))) == 0  # 횟수도 안 씀


def test_guest_daily_limit_then_signup_message(app, client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    for left in (2, 1, 0):
        assert try_mix(client, pool["kimchi"], pool["risotto"]).status_code == 302
        assert f"오늘 남은 체험 <b>{left}</b>/3번" in client.get("/mix").get_data(as_text=True) or left == 0
    r = try_mix(client, pool["kimchi"], pool["risotto"])
    html = r.get_data(as_text=True)
    assert r.status_code == 429 and "하루 3번까지" in html and "무료로 가입하기" in html
    assert len(m.prompts) == 3
    assert "오늘 체험을 모두 썼어요" in client.get("/mix").get_data(as_text=True)


def test_guest_limit_resets_next_day(app, client, pool, fake_ai):
    fake_ai(MIX_ANSWER)
    for _ in range(3):
        try_mix(client, pool["kimchi"], pool["risotto"])
    with app.app_context():
        for c in db.session.scalars(db.select(GuestAICall)):
            c.at = utcnow() - timedelta(days=1, hours=1)
        db.session.commit()
    assert try_mix(client, pool["kimchi"], pool["risotto"]).status_code == 302


def test_clearing_cookies_is_capped_by_ip(app, pool, fake_ai, monkeypatch):
    fake_ai(MIX_ANSWER)
    monkeypatch.setattr(guest, "GUEST_GLOBAL_PER_MIN", 100)
    codes = [try_mix(app.test_client(), pool["kimchi"], pool["risotto"]).status_code   # 매번 새 브라우저 = 쿠키 없음
             for _ in range(guest.GUEST_IP_DAILY_LIMIT + 1)]
    assert codes[:-1] == [302] * guest.GUEST_IP_DAILY_LIMIT and codes[-1] == 429
    # 다른 IP(다른 사람)는 그대로 쓸 수 있다
    assert try_mix(app.test_client(), pool["kimchi"], pool["risotto"], ip="10.0.0.2").status_code == 302
    with app.app_context():
        ips = set(db.session.scalars(db.select(GuestAICall.ip_key)))
        assert "10.0.0.1" not in ips and all(len(k) == 32 for k in ips)  # IP 원래 값은 저장하지 않는다


def test_guest_global_busy_limit(app, pool, fake_ai, monkeypatch):
    fake_ai(MIX_ANSWER)
    monkeypatch.setattr(guest, "GUEST_GLOBAL_PER_MIN", 2)
    codes = [try_mix(app.test_client(), pool["kimchi"], pool["risotto"], ip=f"10.0.1.{i}").status_code for i in range(3)]
    assert codes == [302, 302, 429]


def test_failed_ai_call_is_not_counted(app, client, pool, fake_ai):
    fake_ai(exc=RuntimeError("503 overloaded"))
    r = try_mix(client, pool["kimchi"], pool["risotto"])
    assert r.status_code == 503
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(GuestAICall.id))) == 0
    assert "오늘 남은 체험 <b>3</b>/3번" in client.get("/mix").get_data(as_text=True)


def claim_flow(client, loc, via):
    """체험 결과 → '로그인하고 저장'/'가입하고 저장' → 로그인·가입 → 결과로 돌아오기"""
    claim = loc.replace("?t=", "/claim?t=")
    r = client.get(claim)
    assert r.status_code == 302 and "/login" in r.headers["Location"]  # 저장하려면 로그인
    if via == "login":
        r = client.post("/login?next=" + claim.replace("?", "%3F").replace("&", "%26").replace("=", "%3D"),
                        data={"username": "cook01", "password": "password123"})
    else:
        r = client.post("/register?next=" + claim.replace("?", "%3F").replace("=", "%3D"),
                        data={"username": "newbie01", "nickname": "새내기", "password": "password123",
                              "password2": "password123", "agree": "y"})
    assert r.status_code == 302 and r.headers["Location"].endswith(claim.split("localhost")[-1]), r.headers["Location"]
    r = client.get(r.headers["Location"])
    assert r.status_code == 302 and "/ai/drafts/" in r.headers["Location"]
    return r.headers["Location"]


@pytest.mark.parametrize("via", ["login", "register"])
def test_login_or_signup_continues_with_same_result(app, client, pool, fake_ai, via):
    fake_ai(MIX_ANSWER)
    loc = try_mix(client, pool["kimchi"], pool["risotto"]).headers["Location"]
    draft_url = claim_flow(client, loc, via)
    page = client.get(draft_url).get_data(as_text=True)
    assert "방금 만든 조합 결과를 이어서" in page and "버섯 크림 김치볶음밥" in page and "내 레시피로 저장" in page
    # 저장 → 나만 보기 레시피 (원본 2개 출처 포함). 공개는 상세 화면에서
    r = client.post(draft_url + "/save")
    with app.app_context():
        rec = db.session.get(Recipe, int(r.headers["Location"].rsplit("/", 1)[1]))
        assert rec.origin == "ai_mix" and not rec.is_public and [s.source_title for s in rec.sources] == ["김치볶음밥", "버섯 크림 리소토"]
    # 같은 체험 주소를 다시 열어도 새로 복사하지 않고 같은 결과로
    again = client.get(loc.replace("?t=", "/claim?t="))
    assert again.headers["Location"] == draft_url
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(AIDraft.id))) == 1


def test_other_user_cannot_take_claimed_result(app, client, pool, fake_ai, make_user):
    fake_ai(MIX_ANSWER)
    loc = try_mix(client, pool["kimchi"], pool["risotto"]).headers["Location"]
    login(client)
    client.get(loc.replace("?t=", "/claim?t="))
    client.post("/logout")
    login(client, "other01")
    assert client.get(loc.replace("?t=", "/claim?t=")).status_code == 404


def test_logged_in_user_flow_unchanged(app, client, pool, fake_ai):
    fake_ai(MIX_ANSWER)
    login(client)
    html = client.get("/mix").get_data(as_text=True)
    assert "내 레시피" in html and "로그인 없이 체험" not in html
    r = client.post("/mix", data={"own": pool["kimchi"], "other": pool["risotto"], "servings": 2})
    assert r.status_code == 302 and "/ai/drafts/" in r.headers["Location"]
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(GuestAICall.id))) == 0
        assert db.session.scalar(db.select(db.func.count(GuestDraft.id))) == 0


def test_detail_mix_button_preselects_recipe_for_guest(client, pool):
    html = client.get(f"/mix?other={pool['risotto']}").get_data(as_text=True)
    assert f'name="other" id="other-id" value="{pool["risotto"]}"' in html
    assert f'name="own" id="own-id" value="{pool["kimchi"]}"' in html


def test_guest_pages_not_indexed(client, pool, fake_ai):
    fake_ai(MIX_ANSWER)
    loc = try_mix(client, pool["kimchi"], pool["risotto"]).headers["Location"]
    assert 'name="robots" content="noindex"' in client.get(loc).get_data(as_text=True)
    assert "Disallow: /ai/" in client.get("/robots.txt").get_data(as_text=True)
