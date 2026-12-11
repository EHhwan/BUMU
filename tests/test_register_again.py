"""레시피 등록을 찾기 쉽게: 상단 '+ 레시피 등록', 휴대폰 아래 메뉴 '등록', 등록 뒤 '하나 더 등록하기'"""
import re

from conftest import login

from app.extensions import db
from app.models import Recipe

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}
FORM = {"category": "밥·덮밥·볶음밥", "servings": 2, "cook_time_min": 15, "ing_name": ["밥"], "ing_qty": ["2"],
        "ing_unit": ["공기"], "step": ["볶아요."], "visibility": "public"}


def tabbar(html):
    return html[html.index('class="rm-tabbar"'):html.index("</nav>", html.index('class="rm-tabbar"'))]


def test_entry_points(app, client, make_user):
    guest = client.get("/", headers=UA).get_data(as_text=True)
    assert "rm-nav-new" not in guest  # 손님은 상단 버튼 없이 로그인·회원가입만
    tabs = tabbar(guest)
    assert tabs.count("<a ") == 5 and ">등록</a>" in tabs
    assert 'class="rm-tab-new" href="/login?next=/recipes/new"' in tabs  # 손님은 로그인 뒤 바로 등록 화면으로
    assert ["홈", "믹스", "등록", "냉장고", "내 레시피"] == re.findall(r"</svg>([^<]+)</a>", tabs)

    make_user()
    login(client)
    home = client.get("/", headers=UA).get_data(as_text=True)
    assert re.search(r'<a class="rm-btn rm-btn-sm rm-hide-sm rm-nav-new" href="/recipes/new"\s*>\+ 레시피 등록</a>', home)
    assert 'class="rm-tab-new" href="/recipes/new"' in tabbar(home)
    page = client.get("/recipes/new", headers=UA).get_data(as_text=True)
    tabs = tabbar(page)
    assert re.search(r'class="rm-tab-new" href="/recipes/new" aria-current=page', tabs)  # 등록 화면에서는 '등록'이 켜짐
    assert tabs.count("aria-current") == 1
    # 등록 화면에는 '등록하고 하나 더'가 있고, 엔터로 제출하면 '등록하기'가 먼저 (문서 순서)
    assert page.index(">등록하기</button>") < page.index('name="then" value="again">등록하고 하나 더</button>')


def test_register_shows_add_another(app, client, make_user):
    make_user()
    login(client)
    r = client.post("/recipes/new", data={**FORM, "title": "스팸 김치볶음밥"}, headers=UA, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "레시피를 등록했어요." in html and '<a class="rm-alert-action" href="/recipes/new">+ 하나 더 등록하기</a>' in html
    assert "<h1" in html and "스팸 김치볶음밥" in html  # 평소처럼 등록한 레시피 화면으로


def test_register_then_again(app, client, make_user):
    make_user()
    login(client)
    r = client.post("/recipes/new", data={**FORM, "title": "제육<덮밥>", "then": "again"}, headers=UA)
    assert r.status_code == 302 and r.headers["Location"].endswith("/recipes/new")
    page = client.get(r.headers["Location"], headers=UA).get_data(as_text=True)
    with app.app_context():
        rid = db.session.scalar(db.select(Recipe.id).where(Recipe.title == "제육<덮밥>"))
    assert rid and f'‘제육&lt;덮밥&gt;’ 레시피를 등록했어요. <a class="rm-alert-action rm-alert-action-quiet" href="/recipes/{rid}">레시피 보기</a>' in page
    assert "<덮밥>" not in page  # 이름은 이스케이프
    assert re.search(r'<details class="rm-panel rm-import"\s+open', page)  # 빈 등록 화면, 붙여넣기 칸 열림
    assert "autofocus" not in page[page.index('id="paste"'):page.index("</textarea>")]

    # 붙여넣기로 채운 레시피였다면 다음 글도 붙여 넣기 쉽게 붙여넣기 칸에 커서
    r = client.post("/recipes/new", data={**FORM, "title": "들기름막국수", "imported": "1", "then": "again"}, headers=UA)
    assert r.headers["Location"].endswith("/recipes/new?again=paste")
    page = client.get(r.headers["Location"], headers=UA).get_data(as_text=True)
    assert "autofocus" in page[page.index('id="paste"'):page.index("</textarea>")]
    r = client.post("/recipes/new", data={**FORM, "title": "잔치국수", "imported": "1"}, headers=UA, follow_redirects=True)
    assert 'href="/recipes/new?again=paste">+ 하나 더 등록하기</a>' in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Recipe.id))) == 3


def test_edit_and_draft_have_no_again_button(app, client, make_user, make_recipe):
    uid = make_user()
    rid = make_recipe(uid, "두부조림")
    login(client)
    page = client.get(f"/recipes/{rid}/edit", headers=UA).get_data(as_text=True)
    assert "등록하고 하나 더" not in page and ">수정 내용 저장</button>" in page
    r = client.post(f"/recipes/{rid}/edit", data={**FORM, "title": "두부조림", "then": "again"}, headers=UA)
    assert r.headers["Location"].endswith(f"/recipes/{rid}")  # 수정은 그대로 레시피 화면으로
