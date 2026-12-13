"""유입 경로 통계: 어디서 들어왔는지 (링크 표시 ?from= → 이전 사이트 도메인 → 직접 방문)"""
from datetime import date

import pytest
from conftest import login, open_page

from app import stats
from app.extensions import db
from app.models import SourceStat

UA = "Mozilla/5.0 (Linux; Android 14) Chrome/131 Mobile Safari/537.36"
HTML = "text/html,application/xhtml+xml,*/*;q=0.8"


@pytest.fixture(autouse=True)
def fixed_day(monkeypatch):
    monkeypatch.setattr(stats, "today_kst", lambda: date(2026, 12, 10))


def visit(client, path="/", ref=None):
    headers = {"User-Agent": UA, "Accept": HTML, "Accept-Language": "ko-KR,ko;q=0.9"}
    if ref:
        headers["Referer"] = ref
    return open_page(client, path, headers, ref)


def counts(app):
    with app.app_context():
        return {s.source: s.visits for s in db.session.scalars(db.select(SourceStat))}


def test_known_sites_get_friendly_names(app):
    cases = {
        "https://www.google.com/": "구글 검색", "https://www.google.co.kr/search?q=x": "구글 검색",
        "https://search.naver.com/search.naver?query=x": "네이버 검색", "https://m.search.naver.com/": "네이버 검색",
        "https://blog.naver.com/someone/123": "네이버 블로그", "https://m.blog.naver.com/x": "네이버 블로그",
        "https://l.instagram.com/?u=x": "인스타그램", "https://www.mangomarket.ai.kr/service/recipemix": "검은망고",
        "https://webiz.im/collab": "위비즈", "https://everytime.kr/": "에브리타임", "https://t.co/abc": "X(트위터)",
        "https://some-blog.example.com/post": "some-blog.example.com",
    }
    for ref, name in cases.items():
        visit(app.test_client(), ref=ref)  # 매번 새 브라우저
        assert counts(app).get(name), (ref, name)


def test_same_browser_same_source_counted_once_a_day(app, client):
    for _ in range(3):
        visit(client, ref="https://www.google.com/")
    visit(client, "/pantry", ref="http://localhost/")      # 사이트 안 이동은 세지 않음
    visit(client, ref="https://search.naver.com/")         # 다른 경로는 따로
    assert counts(app) == {"구글 검색": 1, "네이버 검색": 1}


def test_next_day_counts_again(app, client, monkeypatch):
    visit(client, ref="https://www.google.com/")
    monkeypatch.setattr(stats, "today_kst", lambda: date(2026, 12, 11))
    visit(client, ref="https://www.google.com/")
    with app.app_context():
        assert db.session.scalar(db.select(db.func.sum(SourceStat.visits))) == 2


def test_from_tag_wins_and_is_sanitized(app):
    visit(app.test_client(), "/?from=webiz", ref="https://www.google.com/")
    visit(app.test_client(), "/?from=Insta")
    visit(app.test_client(), "/?utm_source=everytime")
    visit(app.test_client(), "/?from=<script>alert(1)</script>")
    c = counts(app)
    assert c["위비즈"] == 1 and "구글 검색" not in c   # 링크 표시가 먼저
    assert c["인스타그램"] == 1 and c["에브리타임"] == 1
    assert "링크: scriptalert1script" in c                # 특수문자는 지움


def test_direct_visit_and_site_url_is_internal(app):
    visit(app.test_client())
    app.config["SITE_URL"] = "https://bumu.kr"
    visit(app.test_client(), ref="https://bumu.kr/recipes/1")  # 우리 도메인에서 온 것은 사이트 안 이동
    visit(app.test_client(), ref="https://www.bumu.kr/")       # www 주소도 같은 사이트
    assert counts(app) == {"직접 방문": 1}


def test_bots_and_admin_not_counted(app, make_user):
    open_page(app.test_client(), "/", {"User-Agent": "Googlebot/2.1", "Accept": HTML, "Accept-Language": "ko",
                                       "Referer": "https://www.google.com/"}, "https://www.google.com/")
    make_user("boss01", "관리자")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    admin = app.test_client()
    login(admin, "boss01")
    visit(admin, ref="https://www.google.com/")
    assert counts(app) == {}


def test_stats_page_shows_sources(app, make_user):
    visit(app.test_client(), ref="https://www.mangomarket.ai.kr/")
    visit(app.test_client(), "/?from=webiz")
    make_user("boss01", "관리자")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    admin = app.test_client()
    login(admin, "boss01")
    html = admin.get("/stats").get_data(as_text=True)
    assert "유입 경로" in html and "<td>검은망고</td>" in html and "<td>위비즈</td>" in html
    assert "?from=insta" in html
