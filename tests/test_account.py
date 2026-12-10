"""계정 설정(닉네임·비밀번호 변경, 회원 탈퇴), 가입 동의, 신고, 약관 화면, 오류 화면"""
from conftest import login

from app import storage
from app.extensions import db
from app.models import AIDraft, Bookmark, Like, PantryItem, Recipe, Report, Review, User


def test_register_needs_agreement(client):
    data = {"username": "newbie01", "nickname": "요리초보", "password": "password123", "password2": "password123"}
    r = client.post("/register", data=data)
    assert r.status_code == 400 and "가입하려면 동의가 필요해요" in r.get_data(as_text=True)
    page = client.get("/register").get_data(as_text=True)
    assert 'href="/terms"' in page and 'href="/privacy"' in page and "만 14세 이상" in page
    assert client.post("/register", data={**data, "agree": "y"}).status_code == 302


def test_legal_pages_and_links(client):
    for path, title in (("/terms", "이용약관"), ("/privacy", "개인정보 처리방침")):
        html = client.get(path).get_data(as_text=True)
        assert f"<h1>{title}</h1>" in html
    privacy = client.get("/privacy").get_data(as_text=True)
    assert "Google LLC" in privacy and "계정 정보는 보내지 않아요" in privacy and "118" in privacy
    home = client.get("/").get_data(as_text=True)
    footer = home.split('class="rm-footer"')[1]
    assert 'href="/terms"' in footer and 'href="/privacy"' in footer


def test_settings_requires_login_and_is_noindex(client, make_user):
    assert client.get("/me/settings").status_code == 302
    make_user()
    login(client)
    html = client.get("/me/settings").get_data(as_text=True)
    assert "계정 설정" in html and 'content="noindex"' in html and "@cook01" in html
    assert 'href="/me/settings"' in client.get("/me").get_data(as_text=True)  # 마이페이지에서 들어가기


def test_change_nickname(app, client, make_user):
    make_user()
    make_user("other02", "맛탐험가")
    login(client)
    for bad, msg in (("맛탐험가", "이미 사용 중인 닉네임"), ("운 영 자", "쓸 수 없는 닉네임"), ("가", "2~12자")):
        r = client.post("/me/settings/nickname", data={"nick-nickname": bad})
        assert r.status_code == 400 and msg in r.get_data(as_text=True), bad
    r = client.post("/me/settings/nickname", data={"nick-nickname": "요리왕"}, follow_redirects=True)
    assert "지금 닉네임과 같아요" in r.get_data(as_text=True)
    r = client.post("/me/settings/nickname", data={"nick-nickname": " 국물요정 "}, follow_redirects=True)
    assert "‘요리왕’에서 ‘국물요정’" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(db.select(User.nickname).filter_by(username="cook01")) == "국물요정"


def test_change_password_logs_out_other_devices(app, make_user):
    make_user()
    here, there = app.test_client(), app.test_client()
    login(here)
    login(there)
    assert there.get("/me").status_code == 200
    bad = [({"pw-current": "wrong-pass", "pw-password": "newpass456", "pw-password2": "newpass456"}, "지금 비밀번호가 맞지 않아요"),
           ({"pw-current": "password123", "pw-password": "password123", "pw-password2": "password123"}, "다른 비밀번호"),
           ({"pw-current": "password123", "pw-password": "newpass456", "pw-password2": "newpass457"}, "서로 달라요"),
           ({"pw-current": "password123", "pw-password": "short", "pw-password2": "short"}, "8~64자")]
    for data, msg in bad:
        r = here.post("/me/settings/password", data=data)
        assert r.status_code == 400 and msg in r.get_data(as_text=True), msg
    r = here.post("/me/settings/password", data={"pw-current": "password123", "pw-password": "newpass456",
                                                  "pw-password2": "newpass456"}, follow_redirects=True)
    assert "비밀번호를 바꿨어요" in r.get_data(as_text=True)
    assert here.get("/me").status_code == 200       # 바꾼 기기는 그대로 로그인
    assert there.get("/me").status_code == 302      # 다른 기기는 로그아웃
    fresh = app.test_client()
    assert login(fresh, password="password123").status_code == 401
    assert login(fresh, password="newpass456").status_code == 302


def test_old_session_format_is_logged_out(app, client, make_user):
    uid = make_user()
    with client.session_transaction() as s:
        s["_user_id"] = str(uid)  # 예전 형식(번호만)은 더 이상 통하지 않는다
    assert client.get("/me").status_code == 302


def test_delete_account_removes_everything(app, client, make_user, make_recipe, monkeypatch):
    me = make_user()
    other = make_user("other02", "맛탐험가")
    mine = make_recipe(me, title="내 레시피")
    private = make_recipe(me, title="비공개 레시피", public=False)
    theirs = make_recipe(other, title="남의 레시피")
    with app.app_context():
        db.session.add_all([
            Review(user_id=me, recipe_id=theirs, rating=5, photo_key="me-on-theirs.jpg"),   # 내가 쓴 후기
            Review(user_id=other, recipe_id=mine, rating=4, photo_key="theirs-on-mine.jpg"),  # 내 레시피에 달린 후기
            Like(user_id=me, recipe_id=theirs), Bookmark(user_id=me, recipe_id=theirs),
            PantryItem(user_id=me, name="김치"),
            AIDraft(user_id=me, kind="ai_mix", payload="{}"),
            Report(reporter_id=me, target_type="recipe", target_id=theirs, reason="spam"),
        ])
        db.session.commit()
    deleted = []
    monkeypatch.setattr(storage, "delete", lambda key: deleted.append(key))
    login(client)
    assert client.post("/me/delete", data={"del-password": "wrong-pass", "del-confirm": "y"}).status_code == 400
    r = client.post("/me/delete", data={"del-password": "password123"})
    assert r.status_code == 400 and "확인란을 체크" in r.get_data(as_text=True)
    r = client.post("/me/delete", data={"del-password": "password123", "del-confirm": "y"}, follow_redirects=True)
    assert "탈퇴했어요" in r.get_data(as_text=True)
    assert client.get("/me").status_code == 302  # 로그아웃됨
    with app.app_context():
        assert db.session.get(User, me) is None
        assert db.session.get(Recipe, mine) is None and db.session.get(Recipe, private) is None
        assert db.session.get(Recipe, theirs) is not None
        assert db.session.scalar(db.select(db.func.count()).select_from(Review)) == 0
        for model in (Like, Bookmark, PantryItem, AIDraft):
            assert db.session.scalar(db.select(db.func.count()).select_from(model)) == 0, model
        rep = db.session.scalar(db.select(Report))
        assert rep is not None and rep.reporter_id is None  # 신고 기록은 남고 신고자만 비워짐
    assert sorted(deleted) == ["me-on-theirs.jpg", "theirs-on-mine.jpg"]
    # 같은 아이디로 다시 가입할 수 있다
    r = client.post("/register", data={"username": "cook01", "nickname": "요리왕", "password": "password123",
                                       "password2": "password123", "agree": "y"})
    assert r.status_code == 302


def test_admin_cannot_delete_self(app, client, make_user):
    make_user("boss01", "운영")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    login(client, "boss01")
    r = client.post("/me/delete", data={"del-password": "password123", "del-confirm": "y"}, follow_redirects=True)
    assert "관리자 계정은 여기서 탈퇴할 수 없어요" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(db.select(User).filter_by(username="boss01")) is not None


# ---------- 신고 ----------
def _setup_report(app, make_user, make_recipe):
    me = make_user()
    other = make_user("other02", "맛탐험가")
    rid = make_recipe(other, title="수상한 레시피")
    with app.app_context():
        v = Review(user_id=other, recipe_id=rid, rating=1, comment="광고 링크")
        db.session.add(v)
        db.session.commit()
        return me, other, rid, v.id


def test_report_recipe_and_review(app, client, make_user, make_recipe):
    me, other, rid, vid = _setup_report(app, make_user, make_recipe)
    html = client.get(f"/recipes/{rid}").get_data(as_text=True)
    assert "rm-report-login" in html and "rm-report\"" not in html  # 로그인 전에는 로그인 링크만
    assert client.post(f"/report/recipe/{rid}", data={"reason": "spam"}).status_code == 302
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Report)) == 0  # 로그인 필요
    login(client)
    html = client.get(f"/recipes/{rid}").get_data(as_text=True)
    assert f'action="/report/recipe/{rid}"' in html and f'action="/report/review/{vid}"' in html
    r = client.post(f"/report/recipe/{rid}", data={"reason": "nope"}, follow_redirects=True)
    assert "신고 이유를 골라 주세요" in r.get_data(as_text=True)
    r = client.post(f"/report/recipe/{rid}", data={"reason": "copyright", "detail": "블로그 사진 도용"}, follow_redirects=True)
    assert "신고가 접수됐어요" in r.get_data(as_text=True)
    r = client.post(f"/report/recipe/{rid}", data={"reason": "spam"}, follow_redirects=True)
    assert "이미 신고했어요" in r.get_data(as_text=True)
    client.post(f"/report/review/{vid}", data={"reason": "spam"})
    with app.app_context():
        reps = db.session.scalars(db.select(Report).order_by(Report.id)).all()
        assert [(x.target_type, x.reason, x.detail) for x in reps] == [("recipe", "copyright", "블로그 사진 도용"),
                                                                     ("review", "spam", "")]
    assert client.post("/report/comment/1", data={"reason": "spam"}).status_code == 404
    assert client.post("/report/recipe/99999", data={"reason": "spam"}).status_code == 404


def test_cannot_report_own_or_private(app, client, make_user, make_recipe):
    me = make_user()
    other = make_user("other02", "맛탐험가")
    mine = make_recipe(me, title="내 레시피")
    hidden = make_recipe(other, title="남의 비공개", public=False)
    login(client)
    r = client.post(f"/report/recipe/{mine}", data={"reason": "spam"}, follow_redirects=True)
    assert "내가 쓴 글은 신고할 수 없어요" in r.get_data(as_text=True)
    assert 'action="/report/recipe/' not in client.get(f"/recipes/{mine}").get_data(as_text=True)
    assert client.post(f"/report/recipe/{hidden}", data={"reason": "spam"}).status_code == 404


def test_admin_reports_page_and_resolve(app, client, make_user, make_recipe):
    me, other, rid, vid = _setup_report(app, make_user, make_recipe)
    make_user("boss01", "운영")
    third = make_user("third03", "세번째")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    with app.app_context():
        db.session.add_all([Report(reporter_id=me, target_type="recipe", target_id=rid, reason="spam"),
                            Report(reporter_id=third, target_type="recipe", target_id=rid, reason="abuse", detail="욕설"),
                            Report(reporter_id=me, target_type="review", target_id=vid, reason="spam"),
                            Report(reporter_id=me, target_type="recipe", target_id=424242, reason="etc")])
        db.session.commit()
    login(client)
    assert client.get("/admin/reports").status_code == 404  # 일반 회원은 못 봄
    client.post("/logout")
    login(client, "boss01")
    html = client.get("/admin/reports").get_data(as_text=True)
    assert "처리 전 4" in html and "수상한 레시피" in html and "광고 링크" in html and "“욕설”" in html
    assert "이미 삭제된 레시피예요" in html
    assert "처리 전 신고" in client.get("/admin/").get_data(as_text=True)
    with app.app_context():
        first = db.session.scalar(db.select(Report.id).where(Report.target_type == "recipe", Report.target_id == rid))
    r = client.post(f"/admin/reports/{first}/resolve", follow_redirects=True)
    assert "신고 2건을 처리 완료" in r.get_data(as_text=True)  # 같은 레시피의 신고 두 건이 함께
    assert "처리 전 2" in client.get("/admin/reports").get_data(as_text=True)
    assert "처리 완료" in client.get("/admin/reports?all=1").get_data(as_text=True)


def test_error_page_offers_next_steps(client):
    r = client.get("/no-such-page")
    html = r.get_data(as_text=True)
    assert r.status_code == 404 and 'name="q"' in html and 'href="/mix"' in html and 'href="/pantry"' in html


def test_drawer_has_settings_and_legal(client, make_user):
    make_user()
    login(client)
    drawer = client.get("/").get_data(as_text=True).split('id="rm-drawer"')[1].split("<main")[0]
    assert 'href="/me/settings"' in drawer and 'href="/privacy"' in drawer and 'href="/terms"' in drawer


def test_privacy_lists_photo_storage_and_officer_only_when_set(app, client, monkeypatch):
    html = client.get("/privacy").get_data(as_text=True)
    assert "Supabase" not in html and "(후기 사진 포함)" in html and "AWS us-west-2" in html
    assert "개인정보 보호책임자: 버무 운영자" in html
    monkeypatch.setattr(storage, "enabled", lambda: True)
    app.config["PRIVACY_OFFICER"] = "홍길동"
    html = client.get("/privacy").get_data(as_text=True)
    assert "Supabase, Inc." in html and "개인정보 보호책임자: 홍길동 (버무 운영자)" in html
