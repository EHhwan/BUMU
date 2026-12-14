"""첫 화면 '인기 믹스 레시피', 인기 1위 믹스 예시, AI 레시피 상세의 원본 링크"""
import json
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
    assert len(titles) == 8  # 공개 믹스 8개 (최대 9개까지 가로로 넘기며 봄)
    assert titles[:2] == ["후기 2개 믹스", "좋아요 3개 믹스"]
    assert titles[2:] == [f"새 믹스 {i}" for i in range(5, -1, -1)]  # 나머지는 최신 AI 믹스로 채움
    assert "비공개 믹스" not in titles and "직접 쓴 레시피" not in titles
    html = client.get("/").get_data(as_text=True)
    assert 'id="mix-grid"' in html and 'data-scroll-target="mix-grid"' in html  # PC 용 ‹ › 버튼


def test_mix_card_shows_pair_and_badge(app, client, make_user, make_recipe):
    a, kimchi, risotto, _ = setup(app, make_user, make_recipe)
    make_mix(app, make_recipe, a, "버섯 크림 김치볶음밥", kimchi, risotto)
    section = client.get("/").get_data(as_text=True).split('id="mixes-title"')[1].split("</section>")[0]
    assert "김치볶음밥 <b aria-hidden=\"true\">+</b> 버섯 크림 리소토" in section
    assert "AI 조합" in section


def test_sample_board_uses_real_top_mix_or_keeps_example(app, client, make_user, make_recipe):
    html = client.get("/").get_data(as_text=True)
    assert 'aria-label="믹스 예시"' in html and "버섯 크림 김치볶음밥" in html  # 믹스가 없으면 예시 그대로
    a, kimchi, risotto, egg = setup(app, make_user, make_recipe)
    html = client.get("/").get_data(as_text=True)
    assert "오늘의 추천 조합" in html and 'aria-label="믹스 예시"' in html
    top = make_mix(app, make_recipe, a, "대파 달걀 김치볶음밥", kimchi, egg)
    add_fans(app, top, reviews=1)
    make_mix(app, make_recipe, a, "다른 믹스", kimchi, risotto)
    with app.app_context():  # AI 가 남긴 '무엇을 바꿨나'
        db.session.get(Recipe, top).ai_note = json.dumps({"changes": [
            {"type": "keep", "item": "밥"}, {"type": "add", "item": "대파 기름", "reason": "향을 더하려고"},
            {"type": "quantity", "item": "김치 1컵 → 2/3컵", "reason": "짜지 않게"}, {"type": "order", "item": "달걀 먼저"}]})
        db.session.commit()
    html = client.get("/").get_data(as_text=True)
    assert 'aria-label="믹스 예시"' not in html
    card = html.split('class="rm-showcase"')[1].split("</a>")[0]  # 결과(C)를 먼저 보여 주는 A + B = C 카드
    assert f'href="/recipes/{top}"' in card and 'data-track="home_showcase"' in card
    assert "<span>김치볶음밥</span>" in card and "<span>대파 달걀 덮밥</span>" in card and "<strong>대파 달걀 김치볶음밥</strong>" in card
    assert "<b>더함</b> 대파 기름 — 향을 더하려고" in card and "<b>양 조절</b> 김치 1컵 → 2/3컵 — 짜지 않게" in card
    assert "달걀 먼저" not in card and "<b>바꿈</b> 밥" not in card  # 두 가지까지, 그대로 둔 것은 빼고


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
