"""예상 궁합(코드 계산)과 같은 조합 결과 저장"""
import re
from types import SimpleNamespace as N

import pytest
from conftest import MIX_ANSWER, login

from app import pairing
from app.extensions import db
from app.models import GuestAICall, MixCache, Recipe


def R(i, title, category, ings):
    return N(id=i, title=title, category=category, ingredients=[N(name=x) for x in ings])


KIMCHI = R(1, "김치볶음밥", "밥·덮밥·볶음밥", ["밥", "김치", "대파", "식용유", "간장"])
EGG = R(2, "대파 달걀 덮밥", "밥·덮밥·볶음밥", ["밥", "달걀", "대파", "간장", "식용유"])
RISOTTO = R(3, "버섯 크림 리소토", "밥·덮밥·볶음밥", ["밥", "버섯", "우유", "치즈", "소금"])
NOODLE = R(4, "들기름 비빔국수", "면", ["국수", "들기름", "간장", "김"])
SOUP = R(5, "감자 양파 수프", "국·탕·찌개", ["감자", "양파", "우유", "버터", "소금"])
MUFFIN = R(7, "초코 머핀", "간식·디저트", ["밀가루", "초콜릿", "설탕", "버터"])
STEW = R(8, "김치찌개", "국·탕·찌개", ["김치", "돼지고기", "두부", "대파", "고춧가루"])


@pytest.mark.parametrize("a,b,level", [(KIMCHI, EGG, "good"), (KIMCHI, RISOTTO, "good"), (NOODLE, SOUP, "try"),
                                       (MUFFIN, STEW, "bold")])
def test_levels(a, b, level):
    assert pairing.pair_score(a, b)["level"] == level


def test_reasons_and_symmetry():
    r = pairing.pair_score(KIMCHI, EGG)
    assert r["score"] == pairing.pair_score(EGG, KIMCHI)["score"]   # 순서와 상관없이 같은 점수
    assert "둘 다 밥·덮밥·볶음밥 요리예요" in r["reasons"] and any("대파" in x and "겹쳐요" in x for x in r["reasons"])
    bold = pairing.pair_score(MUFFIN, STEW)
    assert bold["reasons"][0] == "디저트와 식사 요리라 어울리기 어려워요"
    assert not any("크림" in x for x in bold["reasons"])            # 디저트와 식사는 맛 보완을 따지지 않음
    assert pairing.pair_score(KIMCHI, KIMCHI) is None
    assert 5 <= bold["score"] <= 98


def test_partners_best_first():
    top, scores = pairing.partners(KIMCHI, [EGG, RISOTTO, NOODLE, MUFFIN, KIMCHI])
    assert [r.title for r, _ in top][:2] == ["버섯 크림 리소토", "대파 달걀 덮밥"] and KIMCHI.id not in scores
    assert scores[MUFFIN.id] < scores[NOODLE.id] < scores[EGG.id]


# ---------- 화면과 API ----------
@pytest.fixture
def pool(make_user, make_recipe):
    a = make_user("cook01", "요리왕")
    b = make_user("other01", "민수")
    return {"kimchi": make_recipe(a, "김치볶음밥", ingredients=(("밥", 2, "공기"), ("김치", 200, "g"), ("대파", 0.5, "대"))),
            "egg": make_recipe(b, "대파 달걀 덮밥", ingredients=(("밥", 2, "공기"), ("달걀", 3, "개"), ("대파", 1, "대"))),
            "muffin": make_recipe(b, "초코 머핀", category="간식·디저트",
                                  ingredients=(("밀가루", 100, "g"), ("초콜릿", 50, "g"), ("설탕", 2, "큰술"))),
            "secret": make_recipe(b, "비공개", public=False)}


def test_mix_page_shows_pairing_and_partners(client, pool):
    html = client.get(f"/mix?own={pool['kimchi']}&other={pool['egg']}").get_data(as_text=True)
    assert "예상 궁합" in html and "잘 어울려요" in html and "잘 맞는 짝꿍" in html
    assert 'class="rm-score-badge good"' in html and 'class="rm-option-thumb"' in html and "data-progress" in html


def test_pairing_api(client, pool):
    data = client.get(f"/mix/pairing?a={pool['kimchi']}&b={pool['muffin']}").get_json()
    assert data["pair"]["level"] == "bold" and data["partners"][0]["title"] == "대파 달걀 덮밥"
    assert str(pool["egg"]) in data["scores"] and str(pool["secret"]) not in data["scores"]
    assert client.get(f"/mix/pairing?a={pool['secret']}").status_code == 404   # 남의 비공개 레시피는 안 됨
    assert client.get("/mix/pairing?a=99999").status_code == 404
    assert client.get(f"/mix/pairing?a={pool['kimchi']}").get_json()["pair"] is None


# ---------- 같은 조합 결과 저장 ----------
def test_same_combo_reuses_result_without_ai(app, client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    login(client)
    data = {"own": pool["kimchi"], "other": pool["egg"], "goal": "한 그릇으로", "servings": 2}
    first = client.post("/mix", data=data)
    second = client.post("/mix", data={**data, "goal": "  한   그릇으로 "})   # 띄어쓰기만 다르면 같은 목표
    assert first.status_code == second.status_code == 302 and first.headers["Location"] != second.headers["Location"]
    assert len(m.prompts) == 1                                                # AI 는 한 번만
    assert "바로 불러왔어요" in client.get(second.headers["Location"]).get_data(as_text=True)
    client.post("/mix", data={**data, "servings": 3})                         # 인분이 다르면 새로
    client.post("/mix", data={**data, "goal": "매콤하게"})                    # 목표가 다르면 새로
    assert len(m.prompts) == 3
    with app.app_context():
        assert db.session.scalar(db.select(db.func.sum(MixCache.hits))) == 1


def test_edit_invalidates_cache(app, client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    login(client)
    data = {"own": pool["kimchi"], "other": pool["egg"], "servings": 2}
    client.post("/mix", data=data)
    client.post(f"/recipes/{pool['kimchi']}/edit", data={"title": "김치볶음밥 2", "description": "", "category": "밥·덮밥·볶음밥",
                "servings": 2, "cook_time_min": 20, "ing_name": ["밥"], "ing_qty": ["2"],
                "ing_unit": ["공기"], "step": ["볶는다"], "visibility": "public"})
    client.post("/mix", data=data)
    assert len(m.prompts) == 2   # 원본을 고치면 새로 만든다


def test_guest_cache_hit_does_not_use_daily_try(app, client, pool, fake_ai):
    m = fake_ai(MIX_ANSWER)
    data = {"own": pool["kimchi"], "other": pool["egg"], "goal": "한 그릇", "servings": 2}
    for _ in range(5):
        assert client.post("/mix", data=data).status_code == 302
    assert len(m.prompts) == 1
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(GuestAICall.id))) == 1   # 체험 1번만 씀


def test_cache_key_depends_on_order_and_versions():
    from datetime import datetime
    from app.mix_cache import cache_key
    a = N(id=1, updated_at=datetime(2026, 12, 1))
    b = N(id=2, updated_at=datetime(2026, 12, 1))
    assert cache_key(a, b, "목표", 2) == cache_key(a, b, " 목표 ", 2)
    assert cache_key(a, b, "목표", 2) != cache_key(b, a, "목표", 2)          # A·B 순서가 다르면 다른 결과
    assert cache_key(a, b, "목표", 2) != cache_key(N(id=1, updated_at=datetime(2026, 12, 2)), b, "목표", 2)


# ---------- 첫 화면 '오늘의 추천 조합' · 휴대폰 아래 메뉴 ----------
def _p(i, title, category, main=(), flavors=(), temp=None):
    return {"id": i, "title": title, "category": category, "main": set(main), "flavors": set(flavors), "temp": temp}


def test_recommend_prefers_cross_category_and_uses_each_recipe_once():
    from app.pairing import GOOD, recommend
    pool = [_p(1, "김치볶음밥", "밥·덮밥·볶음밥", {"김치", "밥"}, {"매운"}, "hot"),
            _p(2, "참치 김치볶음밥", "밥·덮밥·볶음밥", {"김치", "밥", "참치"}, {"매운"}, "hot"),  # 1과 이름이 거의 같음
            _p(3, "버섯 크림 리소토", "밥·덮밥·볶음밥", {"버섯", "우유", "밥"}, {"크림"}, "hot"),
            _p(4, "제육볶음", "구이·찜·볶음", {"돼지고기", "양파"}, {"매운"}, "hot"),
            _p(5, "초코 머핀", "간식·디저트", {"밀가루", "초콜릿"}, {"단"})]
    picks = recommend(pool, pool, limit=3, seed=0)
    ids = [i for a, b, _ in picks for i in (a, b)]
    assert len(ids) == len(set(ids))  # 한 레시피는 한 번만
    assert all(res["score"] >= GOOD for _, _, res in picks)
    assert {1, 2} not in [{a, b} for a, b, _ in picks]  # 이름이 거의 같은 조합은 빼기
    assert 5 not in ids  # 디저트 + 식사는 추천하지 않음
    first = {pool[a - 1]["category"] for a in picks[0][:2]} if picks else set()
    assert len(first) == 2  # 서로 다른 요리 종류 조합이 먼저
    # 내 레시피(왼쪽) + 다른 레시피(오른쪽)
    mine = recommend([pool[3]], pool[:3], limit=3, seed=0)
    assert mine and all(a == 4 for a, _, _ in mine)


def test_home_combos_link_to_mix_with_both_recipes(app, client, make_user, make_recipe):
    a = make_user()
    rice = make_recipe(a, "김치볶음밥")
    side = make_recipe(a, "대파 달걀 볶음", category="구이·찜·볶음", ingredients=(("달걀", 2, "개"), ("대파", 1, "대"), ("김치", 50, "g")))
    html = client.get("/").get_data(as_text=True)
    board = html.split("오늘의 추천 조합")[1].split("</section>")[0]
    assert f"/mix/quick?a={rice}&amp;b={side}" in board or f"/mix/quick?a={side}&amp;b={rice}" in board
    assert re.search(r'rm-score-badge good"[^>]*>잘 어울려요<', board) and not re.search(r"rm-score-badge[^>]*>\d+%", board)
    # 결과가 아직 없으면 두 레시피가 골라진 믹스 화면으로
    quick = client.get(f"/mix/quick?a={rice}&b={side}")
    assert quick.status_code == 302 and quick.headers["Location"].endswith(f"/mix?own={rice}&other={side}")
    # 링크를 누르면 두 레시피가 골라진 믹스 화면 (로그인 없이)
    page = client.get(f"/mix?own={rice}&other={side}").get_data(as_text=True)
    assert f'name="own" id="own-id" value="{rice}"' in page and f'name="other" id="other-id" value="{side}"' in page
    # 비공개로 바뀐 레시피는 추천하지 않음
    with app.app_context():
        db.session.get(Recipe, side).is_public = False
        db.session.commit()
    assert "오늘의 추천 조합" not in client.get("/").get_data(as_text=True)


def test_mobile_tabbar_marks_current_page(client, make_user):
    html = client.get("/mix").get_data(as_text=True)
    bar = html.split('class="rm-tabbar"')[1].split("</nav>")[0]
    for label in ("홈", "믹스", "냉장고", "내 레시피"):
        assert label in bar
    assert re.search(r'href="/mix"\s+aria-current=page', bar)
    assert "/login?next=/me" in bar or "/login?next=%2Fme" in bar  # 로그인 전에는 로그인 후 내 레시피로
    make_user()
    client.post("/login", data={"username": "cook01", "password": "password123"})
    bar = client.get("/").get_data(as_text=True).split('class="rm-tabbar"')[1].split("</nav>")[0]
    assert 'href="/me"' in bar and re.search(r'href="/"\s+aria-current=page', bar)


def test_mobile_drawer_menu(client, make_user):
    html = client.get("/").get_data(as_text=True)
    assert 'data-drawer-open' in html and 'aria-controls="rm-drawer"' in html
    drawer = html.split('id="rm-drawer"')[1].split('<main')[0]
    assert "AI 레시피 믹스" in drawer and "보유 재료 추천" in drawer and "공공 레시피" in drawer
    assert "로그인" in drawer and "회원가입" in drawer and "로그아웃" not in drawer
    make_user()
    client.post("/login", data={"username": "cook01", "password": "password123"})
    drawer = client.get("/pantry").get_data(as_text=True).split('id="rm-drawer"')[1].split('<main')[0]
    assert "요리왕" in drawer and "로그아웃" in drawer and "레시피 등록" in drawer
    assert re.search(r'href="/pantry"\s+aria-current=page', drawer)



# ---------- 레시피 둘러보기 페이지 (/recipes) ----------
def test_browse_page_lists_without_home_sections(app, client, make_user, make_recipe):
    a = make_user()
    make_recipe(a, "김치볶음밥")
    make_recipe(a, "토마토 파스타", category="면")
    home = client.get("/").get_data(as_text=True)
    assert "오늘의 추천 조합" in home and 'class="rm-home-more"' in home and 'href="/recipes"' in home
    assert 'class="rm-browse is-home"' in home  # 휴대폰에서는 CSS 로 목록을 숨김
    page = client.get("/recipes").get_data(as_text=True)
    assert "<h1 class=\"rm-browse-title\">레시피 둘러보기</h1>" in page and "<title>레시피 둘러보기 · 버무</title>" in page
    assert "오늘의 추천 조합" not in page and "rm-rank-grid" not in page and "rm-home-more" not in page
    assert "김치볶음밥" in page and "토마토 파스타" in page
    assert 'rel="canonical" href="http://localhost/recipes"' in page
    # 필터·정렬 링크와 검색은 /recipes 에 머문다
    assert 'href="/recipes?category=' in page and 'action="/recipes"' in page
    only_noodle = client.get("/recipes?category=면").get_data(as_text=True)
    assert "토마토 파스타" in only_noodle and "김치볶음밥" not in only_noodle.split("<main")[1].split("rm-footer")[0]
    # 공공 레시피 칸의 대표 주소는 예전과 같다
    pub = client.get("/recipes?source=public").get_data(as_text=True)
    assert 'rel="canonical" href="http://localhost/?source=public"' in pub
    assert "/recipes</loc>" in client.get("/sitemap.xml").get_data(as_text=True)


def test_nav_points_to_browse_page(client):
    html = client.get("/recipes").get_data(as_text=True)
    nav = html.split('aria-label="주 메뉴"')[1].split("</nav>")[0]
    assert re.search(r'href="/recipes"\s+aria-current=page>레시피 둘러보기', nav)
