"""카카오 로그인: 처음 가입(닉네임·동의) → 다시 로그인, 취소·위조 state·정지 계정, 계정 설정에서 연결·해제,
비밀번호 없는 회원의 비밀번호 만들기·탈퇴. 카카오 서버는 가짜로 대신한다."""
from urllib.parse import parse_qs, urlsplit

import pytest

from app import kakao_login
from app.extensions import db
from app.models import SocialAccount, User
from conftest import login

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}


@pytest.fixture
def kakao(app, monkeypatch):
    app.config.update(KAKAO_REST_KEY="rest-key-123", SITE_URL="https://bumu.kr")
    calls = {"uid": 777, "fail": False, "token": []}

    def fake_request(method, url, data=None, headers=None):
        if calls["fail"]:
            raise kakao_login.KakaoError("timeout")
        if url == kakao_login.TOKEN_URL:
            calls["token"].append(data)
            return {"access_token": "tok-" + data["code"]}
        assert url == kakao_login.ME_URL and headers["Authorization"].startswith("Bearer tok-")
        return {"id": calls["uid"]}
    monkeypatch.setattr(kakao_login, "_request", fake_request)
    return calls


def go_kakao(client, start="/auth/kakao/start", code="abc"):
    """시작 → (카카오 동의했다고 치고) 콜백까지. 콜백 응답을 돌려준다."""
    r = client.get(start)
    assert r.status_code == 302 and r.headers["Location"].startswith(kakao_login.AUTHORIZE_URL)
    q = parse_qs(urlsplit(r.headers["Location"]).query)
    assert q["client_id"] == ["rest-key-123"] and q["redirect_uri"] == ["https://bumu.kr/auth/kakao/callback"]
    return client.get(f"/auth/kakao/callback?code={code}&state={q['state'][0]}")


def test_signup_then_login(app, client, kakao):
    r = go_kakao(client, "/auth/kakao/start?next=/mix")
    assert r.headers["Location"].endswith("/auth/kakao/signup")
    page = client.get("/auth/kakao/signup", headers=UA).get_data(as_text=True)
    assert "닉네임만 정하면 끝나요" in page
    assert client.post("/auth/kakao/signup", data={"nickname": "카카오요리사"}).status_code == 400  # 동의 없이는 안 됨
    r = client.post("/auth/kakao/signup", data={"nickname": "카카오요리사", "agree": "y"})
    assert r.status_code == 302 and r.headers["Location"] == "/mix"  # 원래 가려던 곳으로
    with app.app_context():
        u = db.session.scalars(db.select(User).filter_by(nickname="카카오요리사")).one()
        assert u.username.startswith("kakao_") and u.has_password is False
        assert db.session.scalars(db.select(SocialAccount.provider_uid).filter_by(user_id=u.id)).one() == "777"
    assert "카카오로 가입" in client.get("/me", headers=UA).get_data(as_text=True)
    client.post("/logout")
    r = go_kakao(client)  # 두 번째부터는 바로 로그인
    assert r.status_code == 302 and "/auth/kakao/signup" not in r.headers["Location"]
    assert "카카오요리사" in client.get("/me", headers=UA).get_data(as_text=True)
    assert kakao["token"][-1]["redirect_uri"] == "https://bumu.kr/auth/kakao/callback"


def test_bad_state_cancel_and_failure(app, client, kakao):
    client.get("/auth/kakao/start")
    r = client.get("/auth/kakao/callback?code=abc&state=forged", follow_redirects=True)
    assert "만료" in r.get_data(as_text=True)
    r = client.get("/auth/kakao/start")
    state = parse_qs(urlsplit(r.headers["Location"]).query)["state"][0]
    r = client.get(f"/auth/kakao/callback?error=access_denied&state={state}", follow_redirects=True)
    assert "취소" in r.get_data(as_text=True)
    kakao["fail"] = True
    r = go_kakao(client)
    assert "카카오와 연결하지 못했어요" in client.get(r.headers["Location"]).get_data(as_text=True)
    assert client.get("/auth/kakao/signup").headers["Location"].endswith("/login")  # 동의 없이 가입 화면 못 옴


def test_blocked_and_disabled(app, client, kakao, make_user):
    uid = make_user("cook01", "정지됨")
    with app.app_context():
        db.session.add(SocialAccount(user_id=uid, provider="kakao", provider_uid="777"))
        db.session.get(User, uid).is_blocked = True
        db.session.commit()
    r = go_kakao(client)
    assert "정지" in client.get(r.headers["Location"]).get_data(as_text=True)
    assert client.get("/me").status_code == 302  # 로그인되지 않음
    app.config["KAKAO_REST_KEY"] = ""
    assert client.get("/auth/kakao/start").status_code == 404
    assert "카카오로 로그인" not in client.get("/login", headers=UA).get_data(as_text=True)


def test_buttons_shown_when_configured(client, kakao):
    assert "카카오로 로그인" in client.get("/login", headers=UA).get_data(as_text=True)
    assert "카카오로 3초 만에 시작하기" in client.get("/register", headers=UA).get_data(as_text=True)


def test_link_and_unlink_from_settings(app, client, kakao, make_user):
    uid = make_user()
    other = make_user("cook02", "다른사람")
    login(client)
    assert "카카오 계정 연결하기" in client.get("/me/settings", headers=UA).get_data(as_text=True)
    r = go_kakao(client, "/auth/kakao/start?mode=link")
    assert r.headers["Location"].endswith("/me/settings")
    with app.app_context():
        assert db.session.scalars(db.select(SocialAccount.user_id).filter_by(provider_uid="777")).one() == uid
    assert "연결됨" in client.get("/me/settings", headers=UA).get_data(as_text=True)
    client.post("/auth/kakao/unlink")
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(SocialAccount.id))) == 0
    # 이미 다른 회원에게 연결된 카카오 계정은 연결 못 함
    with app.app_context():
        db.session.add(SocialAccount(user_id=other, provider="kakao", provider_uid="777"))
        db.session.commit()
    r = go_kakao(client, "/auth/kakao/start?mode=link")
    assert "이미 다른 버무 계정에 연결" in client.get(r.headers["Location"]).get_data(as_text=True)


def test_kakao_only_user_password_and_delete(app, client, kakao):
    go_kakao(client)
    client.post("/auth/kakao/signup", data={"nickname": "카카오요리사", "agree": "y"})
    page = client.get("/me/settings", headers=UA).get_data(as_text=True)
    assert "비밀번호 만들기" in page and "지금 비밀번호" not in page and "먼저 비밀번호를 만든" not in page
    r = client.post("/auth/kakao/unlink", follow_redirects=True)  # 비밀번호 없이 끊으면 로그인할 방법이 없음
    assert "먼저 비밀번호를 만들어" in r.get_data(as_text=True)
    r = client.post("/me/settings/password", data={"pw-password": "newpass123", "pw-password2": "newpass123"}, follow_redirects=True)
    assert "비밀번호를 만들었어요" in r.get_data(as_text=True)
    with app.app_context():
        u = db.session.scalars(db.select(User).filter_by(nickname="카카오요리사")).one()
        assert u.has_password and u.check_password("newpass123")
        username = u.username
    client.post("/logout")
    assert login(client, username, "newpass123").status_code == 302  # 이제 아이디로도 로그인


def test_kakao_only_user_can_delete_without_password(app, client, kakao):
    go_kakao(client)
    client.post("/auth/kakao/signup", data={"nickname": "곧떠남", "agree": "y"})
    r = client.post("/me/delete", data={"del-confirm": "y"}, follow_redirects=True)
    assert "탈퇴했어요" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(User.id))) == 0
        assert db.session.scalar(db.select(db.func.count(SocialAccount.id))) == 0
