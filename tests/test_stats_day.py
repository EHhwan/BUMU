"""관리 통계: 일별 막대그래프(지표·기간 선택), 날짜를 누르면 그날만 보기"""
import re
from datetime import timedelta

import pytest
from conftest import login

from app.extensions import db
from app.models import DailyStat, MixLog, Review, SourceStat
from app.stats import _nice_max, today_kst


@pytest.fixture
def admin(app, client, make_user, make_recipe):
    make_user("boss01", "운영")
    cook = make_user("cook02", "맛탐험가")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    rid = make_recipe(cook, "김치볶음밥")
    today = today_kst()
    with app.app_context():
        db.session.add_all([
            DailyStat(day=today, views=40, visitors=12, new_visitors=5, app_opens=1, installs=0),
            DailyStat(day=today - timedelta(days=2), views=9, visitors=3, new_visitors=3, app_opens=0, installs=1),
            SourceStat(day=today, source="네이버 검색", visits=7),
            Review(user_id=cook, recipe_id=rid, rating=5),
            MixLog(user_id=cook, title_a="김치볶음밥", title_b="크림 리소토", goal="한 그릇", predicted=93,
                   result_title="크림 김치볶음밥", vote=1),
            MixLog(is_guest=True, title_a="된장국", title_b="계란찜", predicted=58, cached=True),
        ])
        db.session.commit()
    login(client, "boss01")
    return {"today": today}


def bars(html):
    return re.findall(r'class="rm-chart-col( is-selected)?" href="[^"]*day=(\d{4}-\d\d-\d\d)"', html)


def test_overall_view_has_chart_and_day_links(client, admin):
    html = client.get("/stats").get_data(as_text=True)
    found = bars(html)
    assert len(found) == 30 and found[-1][1] == admin["today"].isoformat() and not any(s for s, _ in found)
    assert "일별 방문자" in html and "합계 15명" in html  # 12 + 3
    assert f'href="/stats?day={admin["today"].isoformat()}"' in html  # 최근 30일 표의 날짜 링크
    # 지표·기간 바꾸기
    html = client.get("/stats?metric=mixes&days=7").get_data(as_text=True)
    assert len(bars(html)) == 7 and "일별 AI 믹스" in html and "합계 2번" in html
    assert 'aria-pressed="true" href="/stats?metric=mixes&amp;days=7"' in html


def test_day_view_shows_only_that_day(client, admin):
    day = admin["today"].isoformat()
    html = client.get(f"/stats?day={day}").get_data(as_text=True)
    assert "그날만 보기" in html and "전체 보기" in html and "← 전날" in html and "다음 날 →" not in html  # 오늘은 다음 날 없음
    assert '<div class="rm-stat-big">12<small>명</small></div>' in html  # 그날 방문자
    assert "네이버 검색<b>7명</b>" in html
    assert "맛탐험가" in html and "후기 1" in html and "믹스 1" in html            # 그날 활동한 회원
    assert "김치볶음밥 + 크림 리소토" in html and "→ 크림 김치볶음밥" in html and "93%" in html
    assert "체험" in html and "재사용" in html and "👍" in html
    assert "최근 30일 <span" not in html  # 전체용 표는 숨김
    selected = [d for s, d in bars(html) if s]
    assert selected == [day]                                           # 그래프에서 그날 강조
    # 2일 전: 방문 3명, 회원 활동 없음, 다음 날 링크 있음
    old = (admin["today"] - timedelta(days=2)).isoformat()
    html = client.get(f"/stats?day={old}").get_data(as_text=True)
    assert '<div class="rm-stat-big">3<small>명</small></div>' in html and "다음 날 →" in html


def test_bad_day_falls_back_and_admin_only(app, client, admin):
    future = (admin["today"] + timedelta(days=3)).isoformat()
    for q in (f"?day={future}", "?day=nope", "?metric=hack&days=5"):
        html = client.get("/stats" + q).get_data(as_text=True)
        assert "그날만 보기" not in html and len(bars(html)) == 30 and "일별 방문자" in html
    client.post("/logout")
    assert client.get(f"/stats?day={admin['today'].isoformat()}").status_code == 404


def test_nice_max():
    assert [_nice_max(v) for v in (0, 1, 3, 7, 12, 40, 99, 101, 1800)] == [1, 1, 5, 10, 20, 50, 100, 200, 2000]
