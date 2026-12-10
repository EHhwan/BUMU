"""방문 통계와 홈 화면에 추가(PWA)"""
import json
from datetime import date

import pytest

from app import stats
from app.extensions import db
from app.models import DailyStat, Visitor
from conftest import login

BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) Chrome/131 Mobile Safari/537.36",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "ko-KR,ko;q=0.9"}


@pytest.fixture
def day(monkeypatch):
    """통계의 '오늘'을 정해 둔다. set(새 날짜) 로 다음 날로 넘길 수 있다."""
    box = {"d": date(2026, 12, 8)}
    monkeypatch.setattr(stats, "today_kst", lambda: box["d"])
    box["set"] = lambda d: box.update(d=d)
    return box


def stat(app, d):
    with app.app_context():
        s = db.session.get(DailyStat, d)
        return None if s is None else {k: getattr(s, k) for k in ("views", "visitors", "new_visitors", "app_opens", "installs")}


def test_page_view_counts_visitor_once_per_day(app, client, day):
    r = client.get("/", headers=BROWSER)
    assert r.status_code == 200
    assert "rm_vid" in r.headers.get("Set-Cookie", "")
    client.get("/pantry", headers=BROWSER)
    client.get("/", headers=BROWSER)
    assert stat(app, day["d"]) == {"views": 3, "visitors": 1, "new_visitors": 1, "app_opens": 0, "installs": 0}


def test_returning_visitor_next_day(app, client, day):
    client.get("/", headers=BROWSER)
    day["set"](date(2026, 12, 9))
    r = client.get("/", headers=BROWSER)
    assert "rm_vid" not in r.headers.get("Set-Cookie", "")  # 같은 쿠키를 그대로 쓴다
    assert stat(app, date(2026, 12, 9)) == {"views": 1, "visitors": 1, "new_visitors": 0, "app_opens": 0, "installs": 0}
    with app.app_context():
        v = db.session.scalars(db.select(Visitor)).one()
        assert v.days == 2 and v.first_day == date(2026, 12, 8) and v.last_day == date(2026, 12, 9)


def test_two_browsers_are_two_visitors(app, day):
    app.test_client().get("/", headers=BROWSER)
    app.test_client().get("/", headers=BROWSER)
    assert stat(app, day["d"])["visitors"] == 2


def test_bots_static_and_errors_are_not_counted(app, client, day):
    client.get("/", headers={"User-Agent": "Googlebot/2.1 (+http://www.google.com/bot.html)"})
    client.get("/", headers={"User-Agent": "Render/1.0"})
    client.get("/", headers={"User-Agent": "Mozilla/5.0 health-checker", "Accept": "*/*"})  # 화면을 원하지 않는 요청
    client.get("/static/style.css", headers=BROWSER)
    client.get("/없는-주소", headers=BROWSER)
    client.get("/manifest.webmanifest", headers=BROWSER)
    client.get("/offline", headers=BROWSER)
    assert stat(app, day["d"]) is None


def test_bad_cookie_is_replaced(app, client, day):
    client.set_cookie("rm_vid", "'; DROP TABLE visitors; --")
    r = client.get("/", headers=BROWSER)
    assert "rm_vid=" in r.headers.get("Set-Cookie", "")
    assert stat(app, day["d"])["visitors"] == 1


def test_stats_failure_does_not_break_page(app, client, day, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("DB 문제")
    monkeypatch.setattr(stats, "_count_visitor", boom)
    r = client.get("/", headers=BROWSER)
    assert r.status_code == 200 and "레시피" in r.get_data(as_text=True)


def test_app_start_counts_open_and_redirects(app, client, day):
    r = client.get("/app", headers=BROWSER)
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    client.get("/app", headers={"User-Agent": "Googlebot"})
    assert stat(app, day["d"])["app_opens"] == 1


def test_install_counted_once_per_visitor(app, client, day):
    assert client.post("/stats/installed").status_code == 400  # 방문한 적 없는 요청은 세지 않는다
    client.get("/", headers=BROWSER)
    assert client.post("/stats/installed").get_json() == {"ok": True, "counted": True}
    assert client.post("/stats/installed").get_json() == {"ok": True, "counted": False}
    assert stat(app, day["d"])["installs"] == 1


def test_install_works_with_csrf_on(day, tmp_path):
    from app import create_app
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'csrf.db'}"})
    c = app.test_client()
    c.get("/", headers=BROWSER)
    assert c.post("/stats/installed").status_code == 200
    with app.app_context():
        db.engine.dispose()


def test_dashboard_only_for_admin(app, client, make_user, day):
    make_user()
    make_user(username="boss01", nickname="운영자")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    assert client.get("/stats").status_code == 404           # 로그인 안 함
    login(client)
    assert client.get("/stats").status_code == 404           # 운영자 아님
    assert "방문 통계" not in client.get("/").get_data(as_text=True)
    client.post("/logout")
    login(client, "boss01")
    client.get("/", headers=BROWSER)
    r = client.get("/stats", headers=BROWSER)
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "방문 통계" in html and "최근 30일" in html
    assert stat(app, day["d"]) is None  # 관리자가 연 화면과 통계 화면은 세지 않는다


def test_manifest_service_worker_offline(client):
    r = client.get("/manifest.webmanifest")
    assert r.mimetype == "application/manifest+json"
    m = json.loads(r.get_data(as_text=True))
    assert m["start_url"] == "/app" and m["display"] == "standalone" and m["name"] == "버무"
    for icon in m["icons"]:
        assert client.get(icon["src"]).status_code == 200
    assert {i["purpose"] for i in m["icons"]} == {"any", "maskable"}

    sw = client.get("/sw.js")
    assert sw.status_code == 200 and sw.mimetype == "application/javascript"
    assert "no-cache" in sw.headers["Cache-Control"] and "/offline" in sw.get_data(as_text=True)

    off = client.get("/offline")
    assert off.status_code == 200 and "인터넷에 연결되어 있지 않아요" in off.get_data(as_text=True)

    home = client.get("/").get_data(as_text=True)
    assert 'rel="manifest"' in home and "apple-touch-icon.png" in home and "data-install" in home


def test_admin_usernames_from_env(monkeypatch):
    import importlib
    from app import config
    monkeypatch.setenv("ADMIN_USERNAMES", " Boss01 , ,me ")
    importlib.reload(config)
    assert config.Config.ADMIN_USERNAMES == {"boss01", "me"}
    monkeypatch.delenv("ADMIN_USERNAMES")
    importlib.reload(config)
    assert config.Config.ADMIN_USERNAMES == set()


def test_admin_browser_is_not_counted_even_after_logout(app, make_user, day):
    make_user(username="boss01", nickname="운영자")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    admin = app.test_client()
    login(admin, "boss01")
    admin.get("/", headers=BROWSER)
    assert admin.get_cookie("rm_staff").value == "1"  # 관리자 브라우저 표시
    admin.get("/pantry", headers=BROWSER)
    admin.get("/app", headers=BROWSER)
    assert admin.post("/stats/installed").get_json() == {"ok": True, "counted": False}
    admin.post("/logout")
    admin.get("/", headers=BROWSER)              # 로그아웃한 뒤에도 같은 브라우저는 세지 않는다
    assert stat(app, day["d"]) is None

    other = app.test_client()                    # 다른 사람은 그대로 센다
    other.get("/", headers=BROWSER)
    other.get("/app", headers=BROWSER)
    assert stat(app, day["d"]) == {"views": 1, "visitors": 1, "new_visitors": 1, "app_opens": 1, "installs": 0}


def test_server_start_does_not_create_demo_accounts(monkeypatch):
    """예시 계정(비밀번호가 공개된 demo1234)이 배포 서버를 켤 때 다시 생기지 않아야 한다."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "run.py").read_text(encoding="utf-8")
    assert "seed_demo" not in src.replace("seed_demo.py", "")
    yml = (pathlib.Path(__file__).resolve().parent.parent / "render.yaml").read_text(encoding="utf-8")
    assert "SEED_DEMO" not in yml


def test_healthz_is_light_and_not_counted(app, client, day, monkeypatch):
    """서버 깨우기용 주소는 DB 를 쓰지 않고, 방문으로 세지도 않는다."""
    def no_db(*_a, **_k):
        raise AssertionError("healthz 가 DB 를 썼어요")
    monkeypatch.setattr(db.session, "execute", no_db)
    monkeypatch.setattr(db.session, "scalar", no_db)
    r = client.get("/healthz", headers=BROWSER)
    assert r.status_code == 200 and r.get_data(as_text=True) == "ok"
    assert r.mimetype == "text/plain" and "no-store" in r.headers["Cache-Control"]
    monkeypatch.undo()
    assert stat(app, day["d"]) is None


def test_hidden_bots_are_not_counted(app, day):
    """이름을 숨기거나 bot 이 들어가지 않은 수집 프로그램은 세지 않는다"""
    html = "text/html,*/*;q=0.8"
    for headers in (
        {"User-Agent": "Mozilla/5.0 (compatible; Yeti/1.1; +https://naver.me/spd)", "Accept": html, "Accept-Language": "ko"},
        {"User-Agent": "Mozilla/5.0 (compatible; Daum/4.1; +http://cs.daum.net/faq/15/4118.html)", "Accept": html, "Accept-Language": "ko"},
        {"User-Agent": "facebookexternalhit/1.1", "Accept": html, "Accept-Language": "en"},
        {"User-Agent": "kakaotalk-scrap/1.0", "Accept": html, "Accept-Language": "ko"},
        {"User-Agent": BROWSER["User-Agent"], "Accept": html},  # 브라우저인 척하지만 언어 설정이 없음
    ):
        app.test_client().get("/", headers=headers)
    assert stat(app, day["d"]) is None
    # 카카오톡 앱 안 브라우저로 연 실제 사람은 센다
    app.test_client().get("/", headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) KAKAOTALK/10.8.1", "Accept": html,
                                        "Accept-Language": "ko-KR"})
    assert stat(app, day["d"])["visitors"] == 1
