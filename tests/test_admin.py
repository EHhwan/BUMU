"""관리자 화면: 접근 제한, 대시보드 모니터링, 레시피·후기 정리, 사용자 이용 정지"""
import sqlite3

import pytest
from conftest import login

from app import create_app, storage
from app.extensions import db
from app.models import AICall, GuestAICall, Recipe, Review, User


@pytest.fixture
def site(app, make_user, make_recipe):
    make_user("boss01", "관리자")
    cook = make_user("cook02", "맛탐험가")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    rid = make_recipe(cook, title="광고 레시피")
    with app.app_context():
        db.session.add(Review(user_id=cook, recipe_id=rid, rating=1, comment="스팸 후기"))
        db.session.add_all([AICall(user_id=cook) for _ in range(4)] + [GuestAICall(session_key="s", ip_key="i")])
        db.session.commit()
    return {"cook": cook, "rid": rid}


PAGES = ("/admin/", "/admin/recipes", "/admin/reviews", "/admin/users")


def test_only_admin_can_open(client, site):
    for path in PAGES:
        assert client.get(path).status_code == 404  # 로그인 안 함
    login(client, "cook02")
    for path in PAGES:
        assert client.get(path).status_code == 404  # 일반 사용자
    assert client.post(f"/admin/recipes/{site['rid']}/delete").status_code == 404
    assert "관리</a>" not in client.get("/").get_data(as_text=True)
    client.post("/logout")
    login(client, "boss01")
    for path in PAGES:
        assert client.get(path).status_code == 200
    html = client.get("/").get_data(as_text=True)
    assert 'href="/admin/">관리</a>' in html


def test_dashboard_shows_today_and_settings(client, site):
    login(client, "boss01")
    html = client.get("/admin/").get_data(as_text=True)
    assert "회원 4 · 비로그인 체험 1" in html          # 오늘 AI 사용
    assert "맛탐험가" in html and "4번" in html          # 오늘 AI 를 많이 쓴 회원
    assert "Gemini API 키" in html and "후기 사진 저장소 (Supabase)" in html
    assert "광고 레시피" in html and "스팸 후기" not in html  # 최근 레시피 / 최근 후기(별점만)
    assert "noindex" in html


def test_toggle_visibility_and_delete_recipe(app, client, site, monkeypatch):
    deleted = []
    monkeypatch.setattr(storage, "delete", lambda key: deleted.append(key))
    with app.app_context():
        v = db.session.scalar(db.select(Review))
        v.has_photo, v.photo_url, v.photo_key = True, "https://x/p.jpg", "reviews/p.jpg"
        db.session.commit()
    login(client, "boss01")
    client.post(f"/admin/recipes/{site['rid']}/visibility", data={"next": "/admin/recipes?kind=private"})
    with app.app_context():
        assert db.session.get(Recipe, site["rid"]).is_public is False
    assert "광고 레시피" in client.get("/admin/recipes?kind=private").get_data(as_text=True)
    r = client.post(f"/admin/recipes/{site['rid']}/delete", data={"next": "https://evil.example/"})
    assert r.headers["Location"].endswith("/admin/recipes")  # 다른 사이트로는 돌려보내지 않는다
    with app.app_context():
        assert db.session.get(Recipe, site["rid"]) is None and db.session.scalar(db.select(Review)) is None
    assert deleted == ["reviews/p.jpg"]  # 후기 사진도 저장소에서 정리


def test_public_recipe_not_deletable_here(app, client, site, make_user, make_recipe):
    with app.app_context():
        pid = make_recipe(site["cook"], title="공공", origin="public")
    login(client, "boss01")
    assert client.post(f"/admin/recipes/{pid}/delete").status_code == 400


def test_delete_review(app, client, site):
    login(client, "boss01")
    html = client.get("/admin/reviews").get_data(as_text=True)
    assert "스팸 후기" in html
    with app.app_context():
        vid = db.session.scalar(db.select(Review.id))
    client.post(f"/admin/reviews/{vid}/delete")
    with app.app_context():
        assert db.session.get(Review, vid) is None


def test_block_user_logs_out_and_blocks_login(app, site):
    victim, admin = app.test_client(), app.test_client()
    login(victim, "cook02")
    assert "맛탐험가님의 레시피" in victim.get("/").get_data(as_text=True)
    login(admin, "boss01")
    users = admin.get("/admin/users").get_data(as_text=True)
    assert "맛탐험가" in users and "<td>4 (4)</td>" in users  # AI 사용 (오늘)
    admin.post(f"/admin/users/{site['cook']}/block")
    assert "맛탐험가님의 레시피" not in victim.get("/").get_data(as_text=True)  # 바로 로그아웃
    r = login(app.test_client(), "cook02")
    assert r.status_code == 403 and "이용이 정지된 계정" in r.get_data(as_text=True)
    assert "정지" in admin.get("/admin/users?blocked=1").get_data(as_text=True)
    admin.post(f"/admin/users/{site['cook']}/block")  # 해제
    assert login(app.test_client(), "cook02").status_code == 302


def test_cannot_block_admin_or_system_accounts(app, client, site):
    login(client, "boss01")
    with app.app_context():
        boss = db.session.scalar(db.select(User.id).where(User.username == "boss01"))
    client.post(f"/admin/users/{boss}/block")
    with app.app_context():
        assert db.session.get(User, boss).is_blocked is False
    assert "관리자·시스템 계정" in client.get("/admin/users").get_data(as_text=True)


def test_search_recipes_and_users(client, site):
    login(client, "boss01")
    assert "광고 레시피" in client.get("/admin/recipes?q=광고").get_data(as_text=True)
    assert "광고 레시피" not in client.get("/admin/recipes?q=없는제목").get_data(as_text=True)
    assert "맛탐험가" in client.get("/admin/users?q=cook0").get_data(as_text=True)


def test_existing_users_table_gets_block_column(tmp_path):
    path = tmp_path / "old.db"
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path}"})
    with app.app_context():
        db.engine.dispose()
    con = sqlite3.connect(path)
    con.executescript("""
        PRAGMA foreign_keys=OFF;
        CREATE TABLE users_old (id INTEGER PRIMARY KEY, username VARCHAR(20) NOT NULL UNIQUE, nickname VARCHAR(12) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL, created_at DATETIME NOT NULL);
        INSERT INTO users_old VALUES (1, 'old01', '옛사람', 'x', '2026-12-01');
        DROP TABLE users; ALTER TABLE users_old RENAME TO users;
    """)
    con.commit()
    con.close()
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path}"})
    with app.app_context():
        u = db.session.get(User, 1)
        assert u.nickname == "옛사람" and u.is_blocked is False
        db.engine.dispose()
