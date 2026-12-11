"""주간 믹스 챌린지: 공개 전에는 '준비 중'(운영자는 미리 보기), 주제 만들기, 참가 자격, 순위, 우승 표시"""
from datetime import timedelta

from app.extensions import db
from app.models import Challenge, ChallengeEntry, Like, Recipe
from app.stats import today_kst
from conftest import login

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}


def test_closed_shows_soon_and_admin_previews(app, client, make_user):
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    make_user("boss01", "운영자")
    make_user()
    home = client.get("/", headers=UA).get_data(as_text=True)
    link = home.split('href="/challenge"')[1][:30]
    assert "주간 믹스 챌린지" in home and "data-soon" in link and "준비 중" in home
    assert "준비 중이에요" in client.get("/challenge", headers=UA).get_data(as_text=True)
    login(client)
    assert client.post("/challenge/1/enter", data={"recipe_id": 1}).status_code == 404
    client.post("/logout")
    login(client, "boss01")
    assert "data-soon" not in client.get("/", headers=UA).get_data(as_text=True).split('href="/challenge"')[1][:30]  # 운영자는 미리 보기
    r = client.post("/admin/challenges", data={"title": "이번 주 재료: 두부", "starts_on": today_kst().isoformat()}, follow_redirects=True)
    assert "챌린지를 만들었어요" in r.get_data(as_text=True)
    page = client.get("/challenge", headers=UA).get_data(as_text=True)
    assert "관리자 미리 보기" in page and "이번 주 재료: 두부" in page and "6일 남음" in page


def test_enter_rank_winner_when_open(app, client, make_user, make_recipe):
    app.config.update(CHALLENGE_OPEN=True, ADMIN_USERNAMES={"boss01"})
    make_user("boss01", "운영자")
    me = make_user()
    fan = make_user("fan01", "팬")
    with app.app_context():
        ch = Challenge(title="두부 주간", starts_on=today_kst(), ends_on=today_kst() + timedelta(days=6))
        db.session.add(ch)
        db.session.commit()
        cid = ch.id
    good = make_recipe(me, "두부 크림 덮밥", origin="ai_mix")
    second = make_recipe(me, "두부 된장 비빔밥", origin="ai_mix")
    private = make_recipe(me, "비밀 두부 믹스", origin="ai_mix", public=False)
    plain = make_recipe(me, "그냥 두부조림")                     # AI 믹스가 아니면 참가 못 함
    theirs = make_recipe(fan, "팬의 두부 믹스", origin="ai_mix")   # 남의 레시피로는 참가 못 함
    with app.app_context():
        old = make_recipe(me, "지난주 믹스", origin="ai_mix")
        db.session.get(Recipe, old).created_at -= timedelta(days=10)  # 기간 전에 만든 믹스도 안 됨
        db.session.add(Like(user_id=fan, recipe_id=second))
        db.session.commit()
    assert "주간 믹스 챌린지" in client.get("/", headers=UA).get_data(as_text=True)
    login(client)
    page = client.get("/challenge", headers=UA).get_data(as_text=True)
    options = page.split('id="entry-recipe"')[1].split("</select>")[0]
    assert "두부 크림 덮밥" in options and "두부 된장 비빔밥" in options
    assert all(t not in options for t in ("비밀 두부 믹스", "그냥 두부조림", "팬의 두부 믹스", "지난주 믹스"))
    for rid in (private, plain, theirs, old):
        client.post(f"/challenge/{cid}/enter", data={"recipe_id": rid})
    client.post(f"/challenge/{cid}/enter", data={"recipe_id": good})
    client.post(f"/challenge/{cid}/enter", data={"recipe_id": second})
    client.post(f"/challenge/{cid}/enter", data={"recipe_id": good})   # 같은 레시피 두 번은 안 됨
    with app.app_context():
        assert sorted(e.recipe_id for e in db.session.scalars(db.select(ChallengeEntry))) == sorted([good, second])
    page = client.get("/challenge", headers=UA).get_data(as_text=True)
    ranks = page.split('id="entries"')[1]
    assert ranks.index("두부 된장 비빔밥") < ranks.index("두부 크림 덮밥")  # 좋아요 1개가 위로
    with app.app_context():
        entry = db.session.scalars(db.select(ChallengeEntry).filter_by(recipe_id=good)).one()
        eid = entry.id
    client.post("/logout")
    login(client, "boss01")
    client.post(f"/admin/challenges/entries/{eid}/winner")
    client.post("/logout")
    page = client.get("/challenge", headers=UA).get_data(as_text=True).split('id="entries"')[1]
    assert page.index("두부 크림 덮밥") < page.index("두부 된장 비빔밥") and "🏆" in page  # 우승은 맨 위
    login(client)
    client.post(f"/challenge/entries/{eid}/withdraw")
    with app.app_context():
        assert [e.recipe_id for e in db.session.scalars(db.select(ChallengeEntry))] == [second]


def test_past_challenge_and_not_admin(app, client, make_user):
    app.config["CHALLENGE_OPEN"] = True
    make_user()
    with app.app_context():
        ch = Challenge(title="지난 주제", starts_on=today_kst() - timedelta(days=14), ends_on=today_kst() - timedelta(days=8))
        db.session.add(ch)
        db.session.commit()
        cid = ch.id
    page = client.get("/challenge", headers=UA).get_data(as_text=True)
    assert "진행 중인 챌린지가 없어요" in page and "지난 주제" in page
    assert "지난 주제" in client.get(f"/challenge/{cid}", headers=UA).get_data(as_text=True)
    login(client)
    assert client.get("/admin/challenges").status_code == 404


def test_nav_tab_and_wordmark(app, client, make_user):
    html = client.get("/pantry", headers=UA).get_data(as_text=True)
    nav = html.split('class="rm-navlinks"')[1].split("</div>")[0]
    assert "보유 재료 추천" in nav and "주간 믹스 챌린지" in nav and "data-soon" in nav and "rm-soon-pill" in nav
    assert nav.index("보유 재료 추천") < nav.index("주간 믹스 챌린지")  # 보유 재료 추천 옆
    assert html.count('class="rm-wordmark"') == 2 and 'aria-label="버무"' in html  # 헤더·푸터 로고 글자
    app.config["CHALLENGE_OPEN"] = True
    nav = client.get("/challenge", headers=UA).get_data(as_text=True).split('class="rm-navlinks"')[1].split("</div>")[0]
    assert "data-soon" not in nav and "rm-soon-pill" not in nav and 'aria-current=page>주간 믹스 챌린지' in nav.replace("\n", "").replace("  ", "")
