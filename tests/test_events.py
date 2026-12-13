"""데이터 쌓기: 믹스 기록(MixLog), 행동 수(EventStat), 결과 평가 👍👎, 통계 화면"""
import re

import pytest
from conftest import MIX_ANSWER, login, open_page

from app.extensions import db
from app.models import EventStat, MixLog

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0 (iPhone)"}


@pytest.fixture
def pool(make_user, make_recipe):
    a = make_user("cook01", "요리왕")
    b = make_user("other01", "민수")
    return {"kimchi": make_recipe(a, "김치볶음밥"),
            "egg": make_recipe(b, "대파 달걀 덮밥", ingredients=(("밥", 2, "공기"), ("달걀", 3, "개"), ("대파", 1, "대")))}


def _events(app):
    with app.app_context():
        return {e.name: e.count for e in db.session.scalars(db.select(EventStat))}


def _logs(app):
    with app.app_context():
        return db.session.scalars(db.select(MixLog).order_by(MixLog.id)).all()


def test_member_mix_is_logged_then_saved(app, client, pool, fake_ai):
    fake_ai(MIX_ANSWER)
    login(client)
    open_page(client, "/mix", UA)
    data = {"own": pool["kimchi"], "other": pool["egg"], "goal": "한 그릇", "servings": 2}
    r = client.post("/mix", data=data, headers=UA)
    draft_url = r.headers["Location"]
    client.post("/mix", data=data, headers=UA)  # 같은 조합 → 저장된 결과
    logs = _logs(app)
    assert len(logs) == 2 and [x.cached for x in logs] == [False, True]
    first = logs[0]
    assert (first.title_a, first.title_b, first.goal, first.servings) == ("김치볶음밥", "대파 달걀 덮밥", "한 그릇", 2)
    assert first.predicted and first.predicted >= 70 and not first.is_guest and first.user_id
    draft_id = int(re.search(r"/ai/drafts/(\d+)", draft_url).group(1))
    client.post(f"/ai/drafts/{draft_id}/save", headers=UA)
    assert _logs(app)[0].saved_recipe_id is not None
    ev = _events(app)
    assert ev["mix_view"] == 1 and ev["mix_run"] == 2 and ev["mix_ai"] == 1 and ev["mix_cache"] == 1 and ev["mix_save"] == 1


def test_guest_mix_vote_and_claim(app, client, pool, fake_ai):
    fake_ai(MIX_ANSWER)
    r = client.post("/mix", data={"own": pool["kimchi"], "other": pool["egg"], "goal": "", "servings": 2}, headers=UA)
    gid, token = re.search(r"/ai/try/(\d+)\?t=(\w+)", r.headers["Location"]).groups()
    log = _logs(app)[0]
    assert log.is_guest and log.guest_draft_id == int(gid) and log.user_id is None
    # 평가: 👍 → 다시 누르면 취소 → 👎
    r = client.post(f"/ai/try/{gid}/vote", data={"t": token, "vote": 1}, headers={**UA, "Accept": "application/json"})
    assert r.get_json()["vote"] == 1 and _logs(app)[0].vote == 1
    assert client.post(f"/ai/try/{gid}/vote", data={"t": token, "vote": 1}, headers={**UA, "Accept": "application/json"}).get_json()["vote"] is None
    client.post(f"/ai/try/{gid}/vote", data={"t": token, "vote": -1}, headers=UA)
    assert _logs(app)[0].vote == -1
    assert client.post(f"/ai/try/{gid}/vote", data={"t": "wrong", "vote": 1}).status_code == 404
    assert client.post(f"/ai/try/{gid}/vote", data={"t": token, "vote": 5}).status_code == 404
    ev = _events(app)
    assert ev["mix_vote_up"] == 1 and ev["mix_vote_down"] == 1  # 취소는 세지 않음
    # 로그인해서 결과를 가져가면 같은 기록이 회원 결과에 이어진다
    login(client)
    r = client.get(f"/ai/try/{gid}/claim?t={token}")
    draft_id = int(re.search(r"/ai/drafts/(\d+)", r.headers["Location"]).group(1))
    log = _logs(app)[0]
    assert log.draft_id == draft_id and log.user_id is not None


def test_staff_and_bots_are_not_counted(app, client, pool):
    app.config["ADMIN_USERNAMES"] = {"cook01"}
    client.get("/mix", headers={"Accept-Language": "ko", "User-Agent": "Googlebot/2.1"})
    assert _events(app) == {}
    login(client)
    client.get("/mix", headers=UA)
    assert _events(app) == {}  # 운영자


def test_account_delete_keeps_anonymous_log(app, client, pool, fake_ai):
    fake_ai(MIX_ANSWER)
    login(client)
    client.post("/mix", data={"own": pool["kimchi"], "other": pool["egg"], "goal": "", "servings": 2})
    client.post("/me/delete", data={"del-password": "password123", "del-confirm": "y"})
    log = _logs(app)[0]
    assert log.user_id is None and log.title_a == "김치볶음밥" and log.recipe_a_id is None  # 내 레시피는 지워지고 이름만


def test_stats_page_shows_flow_and_mix_summary(app, client, pool, fake_ai):
    fake_ai(MIX_ANSWER)
    other = app.test_client()
    r = other.post("/mix", data={"own": pool["kimchi"], "other": pool["egg"], "goal": "", "servings": 2}, headers=UA)
    gid, token = re.search(r"/ai/try/(\d+)\?t=(\w+)", r.headers["Location"]).groups()
    other.post(f"/ai/try/{gid}/vote", data={"t": token, "vote": 1}, headers=UA)
    app.config["ADMIN_USERNAMES"] = {"cook01"}
    login(client)
    html = client.get("/stats").get_data(as_text=True)
    assert "이용 흐름" in html and "만들기 누름" in html and "AI 믹스 기록" in html
    assert "김치볶음밥 + 대파 달걀 덮밥" in html and "👍 1" in html


def test_mix_view_needs_real_page_open(app, client):
    """믹스 화면을 받아 가기만 하는 수집기는 '믹스 화면 열기'에 들어가지 않는다"""
    for _ in range(3):
        app.test_client().get("/mix", headers=UA)
    app.test_client().get("/mix", headers={"User-Agent": "Mozilla/5.0 (compatible; GPTBot/1.2)", "Accept-Language": "en"})
    assert _events(app).get("mix_view", 0) == 0
    open_page(client, "/mix", UA)          # 실제로 열린 손님 화면
    open_page(client, "/pantry", UA)       # 다른 화면은 믹스로 세지 않음
    assert _events(app)["mix_view"] == 1
