"""요리 모드: 상세 화면의 요리 모드 창, 단계 사진 데이터, 요리 모드 행동 기록"""
import json
import re

from app.extensions import db
from app.models import EventStat
from conftest import login

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}


def test_cook_dialog_and_data(app, client, make_user, make_recipe):
    rid = make_recipe(make_user())
    html = client.get(f"/recipes/{rid}", headers=UA).get_data(as_text=True)
    assert 'id="cook-dialog"' in html and 'id="cook-step-timers"' in html and 'id="cook-ing-toggle"' in html
    assert html.count("data-cook") >= 2  # 옆 칸 + 휴대폰 아래 고정 바
    data = json.loads(re.search(r'<script type="application/json" id="recipe-data">(.*?)</script>', html, re.S).group(1))
    assert data["steps"] == ["볶는다", "섞는다"] and data["step_images"] == ["", ""]


def test_cook_events_recorded(app, client, make_user):
    make_user()
    login(client)
    for name in ("cook_open", "cook_finish", "cook_open"):
        assert client.post(f"/events/{name}", headers=UA).status_code in (200, 204)
    with app.app_context():
        got = {e.name: e.count for e in db.session.scalars(db.select(EventStat))}
    assert got.get("cook_open") == 2 and got.get("cook_finish") == 1
