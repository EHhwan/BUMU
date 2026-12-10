"""작성자 페이지 (/cooks/<id>): 공개 레시피만, 받은 반응, 운영자 AI 레시피·공공 레시피 작성자는 숨김"""
from app.extensions import db
from app.models import Like, Recipe, RecipeSource, Review, User
from conftest import login

UA = {"Accept-Language": "ko-KR", "User-Agent": "Mozilla/5.0"}


def test_cook_page_shows_public_recipes_and_reactions(app, client, make_user, make_recipe):
    cook = make_user("cook01", "요리왕")
    fan = make_user("fan01", "팬")
    pub = make_recipe(cook, "공개 김치볶음밥")
    make_recipe(cook, "비밀 레시피", public=False)
    mixed = make_recipe(cook, "AI 섞은 요리", origin="ai_mix")
    other_mix = make_recipe(fan, "팬이 섞은 요리", origin="ai_mix")
    with app.app_context():
        db.session.add_all([Review(recipe_id=pub, user_id=fan, rating=5, comment="맛있어요"),
                            Review(recipe_id=pub, user_id=cook, rating=5, comment="내 자랑"),  # 자기 후기는 안 셈
                            Like(user_id=fan, recipe_id=pub),
                            RecipeSource(recipe_id=other_mix, position=1, source_recipe_id=pub, source_title="공개 김치볶음밥", source_author="요리왕")])
        db.session.commit()
    html = client.get(f"/cooks/{cook}", headers=UA).get_data(as_text=True)
    assert "요리왕님의 레시피" in html and "공개 김치볶음밥" in html and "비밀 레시피" not in html
    assert "AI 섞은 요리" not in html  # 첫 탭은 직접 쓴 레시피
    stats = html.split('class="rm-inline-stats"')[1].split("</div>")[0]
    assert "<strong>1</strong>받은 ‘만들어 봤어요’" in stats and "<strong>1</strong>받은 좋아요" in stats
    assert "<strong>1</strong>다른 사람이 섞은 믹스" in stats
    assert "AI 섞은 요리" in client.get(f"/cooks/{cook}?tab=ai", headers=UA).get_data(as_text=True)
    # 카드와 상세의 작성자 이름이 이 페이지로 이어진다
    assert f'href="/cooks/{cook}"' in client.get(f"/recipes/{pub}", headers=UA).get_data(as_text=True)
    assert f'href="/cooks/{cook}"' in client.get("/recipes?source=user", headers=UA).get_data(as_text=True)
    assert "내 레시피 관리" not in html
    login(client)
    assert "내 레시피 관리" in client.get(f"/cooks/{cook}", headers=UA).get_data(as_text=True)
    assert f'href="/cooks/{cook}"' in client.get("/me", headers=UA).get_data(as_text=True)


def test_house_and_blocked_and_public_hidden(app, client, make_user, make_recipe):
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    boss = make_user("boss01", "운영자")
    make_recipe(boss, "운영자 직접 레시피")
    house = make_recipe(boss, "버무 AI 레시피", origin="ai_mix")
    html = client.get(f"/cooks/{boss}", headers=UA).get_data(as_text=True)
    assert "운영자 직접 레시피" in html
    assert "버무 AI 레시피" not in client.get(f"/cooks/{boss}?tab=ai", headers=UA).get_data(as_text=True)
    assert f'href="/cooks/{boss}"' not in client.get(f"/recipes/{house}", headers=UA).get_data(as_text=True)
    bad = make_user("bad01", "정지됨")
    with app.app_context():
        db.session.get(User, bad).is_blocked = True
        db.session.commit()
    assert client.get(f"/cooks/{bad}").status_code == 404
    assert client.get("/cooks/99999").status_code == 404
    with app.app_context():
        from app.public_recipes import PUBLIC_USERNAME
        u = User(username=PUBLIC_USERNAME, nickname="공공레시피")
        u.set_password("x" * 12)
        db.session.add(u)
        db.session.commit()
        pid = u.id
        r = Recipe(author_id=pid, origin="public", title="공공 비빔밥", servings=2, cook_time_min=10, category="밥·덮밥·볶음밥")
        db.session.add(r)
        db.session.commit()
        rid = r.id
    assert client.get(f"/cooks/{pid}").status_code == 404
    assert f'href="/cooks/{pid}"' not in client.get(f"/recipes/{rid}", headers=UA).get_data(as_text=True)


def test_sitemap_lists_cooks(app, client, make_user, make_recipe):
    cook = make_user("cook01", "요리왕")
    quiet = make_user("quiet01", "조용")
    make_recipe(cook, "공개 레시피")
    make_recipe(quiet, "비공개", public=False)
    xml = client.get("/sitemap.xml").get_data(as_text=True)
    assert f"/cooks/{cook}</loc>" in xml and f"/cooks/{quiet}</loc>" not in xml
