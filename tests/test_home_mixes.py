"""첫 화면 '인기 믹스 레시피', 인기 1위 믹스 예시, AI 레시피 상세의 원본 링크"""
import re

from app.extensions import db
from app.models import Like, Recipe, RecipeSource, Review, User


def make_mix(app, make_recipe, author, title, a_id, b_id, public=True):
    rid = make_recipe(author, title=title, origin="ai_mix", public=public)
    with app.app_context():
        r = db.session.get(Recipe, rid)
        a, b = db.session.get(Recipe, a_id), db.session.get(Recipe, b_id)
        r.sources = [RecipeSource(position=1, source_recipe_id=a.id, source_title=a.title, source_author=a.author.nickname),
                     RecipeSource(position=2, source_recipe_id=b.id, source_title=b.title, source_author=b.author.nickname)]
        r.description = f"{title} 설명"
        db.session.commit()
    return rid


def add_fans(app, rid, reviews=0, likes=0, tag="f"):
    with app.app_context():
        for i in range(max(reviews, likes)):
            u = User(username=f"{tag}{rid}x{i}", nickname=f"{tag}{rid}n{i}")
            u.set_password("password123")
            db.session.add(u)
            db.session.flush()
            if i < reviews:
                db.session.add(Review(user_id=u.id, recipe_id=rid, rating=5))
            if i < likes:
                db.session.add(Like(user_id=u.id, recipe_id=rid))
        db.session.commit()


def mix_titles(html):
    section = html.split('id="mixes-title"')[1].split("</section>")[0]
    return re.findall(r'<h3><a href="/recipes/\d+">([^<]+)</a></h3>', section)


def setup(app, make_user, make_recipe):
    a = make_user()
    kimchi = make_recipe(a, "김치볶음밥")
    risotto = make_recipe(a, "버섯 크림 리소토")
    egg = make_recipe(a, "대파 달걀 덮밥")
    return a, kimchi, risotto, egg


def test_popular_mixes_order_and_fill(app, client, make_user, make_recipe):
    a, kimchi, risotto, egg = setup(app, make_user, make_recipe)
    liked = make_mix(app, make_recipe, a, "좋아요 3개 믹스", kimchi, egg)
    reviewed = make_mix(app, make_recipe, a, "후기 2개 믹스", kimchi, risotto)  # 2×3 = 6점 > 좋아요 3점
    fresh = [make_mix(app, make_recipe, a, f"새 믹스 {i}", risotto, egg) for i in range(6)]
    make_mix(app, make_recipe, a, "비공개 믹스", kimchi, risotto, public=False)
    make_recipe(a, "직접 쓴 레시피")  # AI 레시피가 아니면 들어가지 않는다
    add_fans(app, liked, likes=3)
    add_fans(app, reviewed, reviews=2, tag="r")
    titles = mix_titles(client.get("/").get_data(as_text=True))
    assert len(titles) == 6
    assert titles[:2] == ["후기 2개 믹스", "좋아요 3개 믹스"]
    assert titles[2:] == ["새 믹스 5", "새 믹스 4", "새 믹스 3", "새 믹스 2"]  # 나머지는 최신 AI 믹스로 채움
    assert "비공개 믹스" not in titles and "직접 쓴 레시피" not in titles
    # 휴대폰에서는 3개만 보이고 '더 보기' (JS·CSS 가 접는다. PC 는 그대로)
    html = client.get("/").get_data(as_text=True)
    assert 'data-collapse' in html and 'data-more="mix-grid"' in html and "AI 믹스 3개 더 보기" in html


def test_mix_card_shows_pair_and_badge(app, client, make_user, make_recipe):
    a, kimchi, risotto, _ = setup(app, make_user, make_recipe)
    make_mix(app, make_recipe, a, "버섯 크림 김치볶음밥", kimchi, risotto)
    section = client.get("/").get_data(as_text=True).split('id="mixes-title"')[1].split("</section>")[0]
    assert "김치볶음밥 <b aria-hidden=\"true\">+</b> 버섯 크림 리소토" in section
    assert "AI 조합" in section


def test_sample_board_uses_real_top_mix_or_keeps_example(app, client, make_user, make_recipe):
    html = client.get("/").get_data(as_text=True)
    assert "믹스 예시" in html and "인기 1위 믹스" not in html  # 레시피가 없으면 예시 그대로
    a, kimchi, risotto, egg = setup(app, make_user, make_recipe)
    html = client.get("/").get_data(as_text=True)
    assert "오늘의 추천 조합" in html and "믹스 예시" not in html and "인기 1위 믹스" not in html
    top = make_mix(app, make_recipe, a, "대파 달걀 김치볶음밥", kimchi, egg)
    add_fans(app, top, reviews=1)
    make_mix(app, make_recipe, a, "다른 믹스", kimchi, risotto)
    html = client.get("/").get_data(as_text=True)
    board = html.split('aria-label="인기 1위 믹스"')[1].split("</div>")[0]
    assert "대파 달걀 김치볶음밥" in board and f'href="/recipes/{top}"' in board
    assert f'href="/recipes/{kimchi}">김치볶음밥</a>' in board and f'href="/recipes/{egg}">대파 달걀 덮밥</a>' in board


def test_mix_section_only_on_landing(app, client, make_user, make_recipe):
    a, kimchi, risotto, _ = setup(app, make_user, make_recipe)
    make_mix(app, make_recipe, a, "버섯 크림 김치볶음밥", kimchi, risotto)
    for path in ("/?q=김치", "/?source=public", "/?category=면"):
        assert 'id="mixes-title"' not in client.get(path).get_data(as_text=True)


def test_ai_detail_links_to_both_sources(app, client, make_user, make_recipe):
    a, kimchi, risotto, _ = setup(app, make_user, make_recipe)
    rid = make_mix(app, make_recipe, a, "버섯 크림 김치볶음밥", kimchi, risotto)
    head = client.get(f"/recipes/{rid}").get_data(as_text=True).split('class="rm-mix-origin"')[1].split("</p>")[0]
    assert f'<a href="/recipes/{kimchi}">김치볶음밥</a>' in head and f'<a href="/recipes/{risotto}">버섯 크림 리소토</a>' in head
    # 원본이 비공개로 바뀌면 링크 대신 이름만
    with app.app_context():
        db.session.get(Recipe, risotto).is_public = False
        db.session.commit()
    head = client.get(f"/recipes/{rid}").get_data(as_text=True).split('class="rm-mix-origin"')[1].split("</p>")[0]
    assert f'href="/recipes/{risotto}"' not in head and "버섯 크림 리소토" in head
