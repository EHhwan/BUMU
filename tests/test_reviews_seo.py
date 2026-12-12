"""'만들어 봤어요' 후기(별점·사진), 순위, 첫 화면 인기 레시피, 검색 노출(SEO)"""
import io
import json
import re
from datetime import timedelta

from PIL import Image

from app.extensions import db
from app.models import Recipe, RecipeSource, Review, utcnow
from conftest import login


def png(w=2000, h=1000, color=(200, 80, 40)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    buf.seek(0)
    return buf


def jpeg_with_gps():
    """위치 정보(EXIF GPS)가 들어 있는 휴대폰 사진 흉내"""
    img = Image.new("RGB", (800, 600), (10, 120, 60))
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"          # Make
    exif[0x8825] = {1: "N", 2: (37.0, 33.0, 0.0)}  # GPSInfo
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    buf.seek(0)
    return buf


def post_review(client, rid, rating=5, comment="", photo=None, **extra):
    data = {"rating": str(rating), "comment": comment, **extra}
    if photo is not None:
        data["photo"] = (photo, "dish.png")
    return client.post(f"/recipes/{rid}/review", data=data, content_type="multipart/form-data")


def reviews(app, rid):
    with app.app_context():
        return db.session.scalars(db.select(Review).where(Review.recipe_id == rid)).all()


def setup_two(make_user, make_recipe):
    author = make_user()
    cook = make_user(username="cook02", nickname="맛탐험가")
    rid = make_recipe(author)
    return author, cook, rid


def test_review_requires_login(app, client, make_user, make_recipe):
    _, _, rid = setup_two(make_user, make_recipe)
    r = post_review(client, rid)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert reviews(app, rid) == []


def test_write_review_with_photo_then_edit(app, client, make_user, make_recipe):
    _, _, rid = setup_two(make_user, make_recipe)
    login(client, "cook02")
    r = post_review(client, rid, 4, "간장을 반만 넣었더니 딱 좋았어요.", png())
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/recipes/{rid}#reviews")
    [v] = reviews(app, rid)
    assert v.rating == 4 and v.has_photo
    with app.app_context():
        v = db.session.get(Review, v.id)
        assert max(v.photo.width, v.photo.height) == 1280  # 2000px → 1280px 로 줄임
        assert Image.open(io.BytesIO(v.photo.data)).format == "JPEG"

    page = client.get(f"/recipes/{rid}").get_data(as_text=True)
    assert "실제로 만들어 본 사람 1명" in page and "간장을 반만" in page and "맛탐험가" in page
    assert "후기 고치기" in page

    # 다시 쓰면 고쳐진다 (한 사람 한 후기), 사진 지우기
    post_review(client, rid, 2, "다시 해 보니 별로", remove_photo="1")
    [v] = reviews(app, rid)
    assert v.rating == 2 and v.comment == "다시 해 보니 별로" and not v.has_photo
    with app.app_context():
        assert db.session.get(Review, v.id).photo is None


def test_photo_location_info_is_removed(app, client, make_user, make_recipe):
    _, _, rid = setup_two(make_user, make_recipe)
    login(client, "cook02")
    post_review(client, rid, 5, photo=jpeg_with_gps())
    [v] = reviews(app, rid)
    r = client.get(f"/recipes/reviews/{v.id}/photo.jpg")
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert len(Image.open(io.BytesIO(r.data)).getexif()) == 0  # 위치·기기 정보 없음
    assert "max-age" in r.headers["Cache-Control"]
    again = client.get(f"/recipes/reviews/{v.id}/photo.jpg", headers={"If-None-Match": r.headers["ETag"]})
    assert again.status_code == 304


def test_bad_input_is_rejected(app, client, make_user, make_recipe):
    _, _, rid = setup_two(make_user, make_recipe)
    login(client, "cook02")
    for bad in ("0", "6", "", "abc"):
        client.post(f"/recipes/{rid}/review", data={"rating": bad})
    post_review(client, rid, 5, "x" * 301)
    r = post_review(client, rid, 5, photo=io.BytesIO(b"this is not an image"))
    assert reviews(app, rid) == []
    assert "사진을 읽지 못했어요" in client.get(r.headers["Location"]).get_data(as_text=True)


def test_too_large_upload_is_handled(app, client, make_user, make_recipe):
    _, _, rid = setup_two(make_user, make_recipe)
    login(client, "cook02")
    app.config["MAX_CONTENT_LENGTH"] = 1000
    r = post_review(client, rid, 5, photo=png())
    assert r.status_code == 302
    assert reviews(app, rid) == []


def test_author_can_review_own_recipe_and_is_marked(app, client, make_user, make_recipe):
    author, _, rid = setup_two(make_user, make_recipe)
    login(client)  # 작성자 (처음 콘텐츠를 직접 만들어 보고 후기를 올리는 경우)
    post_review(client, rid, 5, "직접 만들어 봤어요")
    page = client.get(f"/recipes/{rid}").get_data(as_text=True)
    assert "작성자" in page and len(reviews(app, rid)) == 1


def test_private_recipe_reviews_hidden(app, client, make_user, make_recipe):
    author = make_user()
    make_user(username="cook02", nickname="맛탐험가")
    rid = make_recipe(author, public=False)
    login(client)
    post_review(client, rid, 5, photo=png(300, 300))
    [v] = reviews(app, rid)
    client.post("/logout")
    login(client, "cook02")
    assert post_review(client, rid, 5).status_code == 404
    assert client.get(f"/recipes/reviews/{v.id}/photo.jpg").status_code == 404


def test_delete_own_and_admin_delete(app, client, make_user, make_recipe):
    _, _, rid = setup_two(make_user, make_recipe)
    make_user(username="boss01", nickname="운영자")
    login(client, "cook02")
    post_review(client, rid, 3, "보통")
    client.post("/logout")
    login(client, "cook01")
    post_review(client, rid, 5, "작성자 후기")
    victim = [v for v in reviews(app, rid) if v.comment == "보통"][0]
    # 관리자가 아니면 review_id 를 넣어도 남의 후기를 지울 수 없다 (자기 후기만 지워진다)
    client.post(f"/recipes/{rid}/review/delete", data={"review_id": victim.id})
    assert [v.comment for v in reviews(app, rid)] == ["보통"]
    client.post("/logout")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    login(client, "boss01")
    assert "관리자: 후기 지우기" in client.get(f"/recipes/{rid}").get_data(as_text=True)
    client.post(f"/recipes/{rid}/review/delete", data={"review_id": victim.id})
    assert reviews(app, rid) == []


def add_reviews(app, rid, ratings, days_ago=0, make_user=None, prefix="u"):
    with app.app_context():
        from app.models import User
        for i, rating in enumerate(ratings):
            u = User(username=f"{prefix}{rid}x{i}", nickname=f"{prefix}{rid}n{i}")
            u.set_password("password123")
            db.session.add(u)
            db.session.flush()
            db.session.add(Review(user_id=u.id, recipe_id=rid, rating=rating,
                                  created_at=utcnow() - timedelta(days=days_ago)))
        db.session.commit()


def titles(html):
    return re.findall(r'<h3><a href="/recipes/\d+">([^<]+)</a></h3>', html)


def test_sort_by_made_and_rating(app, client, make_user, make_recipe):
    a = make_user()
    one_five = make_recipe(a, title="별5 하나")
    many_four = make_recipe(a, title="별4 여럿")
    none = make_recipe(a, title="후기 없음")
    low = make_recipe(a, title="별2 둘")
    add_reviews(app, one_five, [5])
    add_reviews(app, many_four, [4, 5, 4, 4, 5])
    add_reviews(app, low, [2, 2])

    made = titles(client.get("/?sort=made").get_data(as_text=True))
    assert made == ["별4 여럿", "별2 둘", "별5 하나", "후기 없음"]
    popular = titles(client.get("/?sort=popular").get_data(as_text=True))
    # 인기순: 별 5점 1개보다 4.4점 5개가 위 (후기가 적으면 보정), 후기 없는 레시피는 맨 아래
    assert popular == ["별4 여럿", "별5 하나", "별2 둘", "후기 없음"]
    assert titles(client.get("/?sort=rating").get_data(as_text=True)) == popular  # 예전 주소도 인기순
    page = client.get("/?sort=popular").get_data(as_text=True)
    assert "인기순" in page and "만들어 본 순" in page and "좋아요순" in page and "별점순" not in page
    assert "만들어 본 사람 <b>5</b>명 · " in page and "<b>4.4</b>" in page  # 카드 문구


def test_home_shows_weekly_ranking_first(app, client, make_user, make_recipe):
    a = make_user()
    old_hit = make_recipe(a, title="예전 인기")
    week_hit = make_recipe(a, title="이번 주 인기")
    make_recipe(a, title="새 레시피")
    add_reviews(app, old_hit, [5, 5, 5, 5], days_ago=30, prefix="o")
    add_reviews(app, week_hit, [4, 4], days_ago=1, prefix="w")
    html = client.get("/").get_data(as_text=True)
    assert "이번 주 인기 레시피" in html
    rank = re.findall(r'class="rm-rank-no">(\d)</span>.*?<h3><a href="/recipes/\d+">([^<]+)</a>', html, re.S)
    assert [t for _, t in rank][:2] == ["이번 주 인기", "예전 인기"]
    assert html.index("두 레시피 섞어 보기") < html.index("이번 주 인기 레시피")  # 할 일(섞어 보기)이 맨 위
    # 검색하거나 다른 정렬·칸을 보면 순위 영역은 숨긴다
    for q in ("/?q=김치", "/?sort=made", "/?source=public"):
        assert "rm-rank-grid" not in client.get(q).get_data(as_text=True)


def test_home_ranking_never_empty_without_reviews(client, make_user, make_recipe):
    make_recipe(make_user(), title="후기 없는 레시피")
    html = client.get("/").get_data(as_text=True)
    assert "rm-rank-grid" in html and "아직 후기가 없어요" in html


def test_recipe_page_seo(app, client, make_user, make_recipe):
    a, cook, rid = setup_two(make_user, make_recipe)
    login(client, "cook02")
    post_review(client, rid, 5, "맛있어요", png(400, 300))
    client.post("/logout")
    html = client.get(f"/recipes/{rid}").get_data(as_text=True)
    assert "<title>김치볶음밥 레시피 · 만드는 법 · 버무</title>" in html
    assert re.search(r'<meta name="description" content="[^"]*재료: 밥, 김치, 대파[^"]*1명, 평균 5.0점', html)
    assert re.search(r'<meta property="og:image" content="http://localhost/recipes/reviews/\d+/photo.jpg"', html)
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
    assert data["@type"] == "Recipe" and data["name"] == "김치볶음밥"
    assert data["aggregateRating"]["ratingCount"] == 1 and data["aggregateRating"]["ratingValue"] == 5.0
    assert data["recipeIngredient"][0] == "밥 2공기" and data["totalTime"] == "PT20M"
    assert data["recipeInstructions"][0]["text"] == "볶는다"


def test_mix_recipe_title_names_both_sources(app, client, make_user, make_recipe):
    a = make_user()
    rid = make_recipe(a, title="대파 달걀 김치볶음밥", origin="ai_mix")
    with app.app_context():
        r = db.session.get(Recipe, rid)
        r.sources = [RecipeSource(position=1, source_title="김치볶음밥", source_author="요리왕"),
                     RecipeSource(position=2, source_title="대파 달걀 덮밥", source_author="민수")]
        db.session.commit()
    html = client.get(f"/recipes/{rid}").get_data(as_text=True)
    # 40자를 넘지 않게 사이트 이름은 빼고, 원본 두 개 이름은 남긴다
    assert "<title>대파 달걀 김치볶음밥 (김치볶음밥 + 대파 달걀 덮밥 믹스) 레시피</title>" in html


def test_private_recipe_has_no_structured_data(client, make_user, make_recipe):
    rid = make_recipe(make_user(), public=False)
    login(client)
    html = client.get(f"/recipes/{rid}").get_data(as_text=True)
    assert "application/ld+json" not in html


def test_robots_and_sitemap(client, make_user, make_recipe):
    a = make_user()
    pub = make_recipe(a, title="공개")
    hidden = make_recipe(a, title="비공개", public=False)
    robots = client.get("/robots.txt")
    assert robots.mimetype == "text/plain"
    body = robots.get_data(as_text=True)
    assert "Sitemap: http://localhost/sitemap.xml" in body and "Disallow: /me" in body and "Disallow: /stats" in body
    sm = client.get("/sitemap.xml")
    assert sm.mimetype == "application/xml"
    xml = sm.get_data(as_text=True)
    assert f"<loc>http://localhost/recipes/{pub}</loc>" in xml
    assert f"/recipes/{hidden}<" not in xml
    assert "<loc>http://localhost/</loc>" in xml


def test_noindex_on_private_pages(client, make_user):
    assert 'name="robots" content="noindex"' in client.get("/login").get_data(as_text=True)
    assert 'noindex, follow' in client.get("/?q=김치").get_data(as_text=True)
    assert 'name="robots"' not in client.get("/").get_data(as_text=True)


def test_site_verification_tags(app, client):
    app.config.update(GOOGLE_SITE_VERIFICATION="g-abc", NAVER_SITE_VERIFICATION="n-xyz")
    html = client.get("/").get_data(as_text=True)
    assert '<meta name="google-site-verification" content="g-abc">' in html
    assert '<meta name="naver-site-verification" content="n-xyz">' in html


def test_google_verification_on_every_page_and_hidden_when_empty(app, client, make_user, make_recipe):
    rid = make_recipe(make_user())
    pages = ("/", "/?source=public", f"/recipes/{rid}", "/login", "/register", "/pantry")
    app.config["GOOGLE_SITE_VERIFICATION"] = ""
    for path in pages:
        assert "google-site-verification" not in client.get(path).get_data(as_text=True), path
    app.config["GOOGLE_SITE_VERIFICATION"] = "token-123"
    for path in pages:
        head = client.get(path).get_data(as_text=True).split("</head>")[0]
        assert '<meta name="google-site-verification" content="token-123">' in head, path


def test_stats_dashboard_counts_reviews(app, client, make_user, make_recipe):
    _, _, rid = setup_two(make_user, make_recipe)
    make_user(username="boss01", nickname="운영자")
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    login(client, "cook02")
    post_review(client, rid, 5, photo=png(300, 300))
    client.post("/logout")
    login(client, "boss01")
    html = client.get("/stats").get_data(as_text=True)
    assert "만들어 봤어요 후기 (사진)" in html and "<dd>1 (1)</dd>" in html


# ---------- 검색 노출 · 링크 공유 (SITE_URL, robots, sitemap, 메타 태그, 기본 이미지, healthz) ----------

def test_site_url_from_env_is_used_everywhere(app, client, make_user, make_recipe):
    rid = make_recipe(make_user(), title="김치볶음밥")
    app.config["SITE_URL"] = "https://example-recipe.site"
    robots = client.get("/robots.txt").get_data(as_text=True)
    assert "Sitemap: https://example-recipe.site/sitemap.xml" in robots
    xml = client.get("/sitemap.xml").get_data(as_text=True)
    assert f"<loc>https://example-recipe.site/recipes/{rid}</loc>" in xml and "localhost" not in xml
    html = client.get(f"/recipes/{rid}?utm=kakao").get_data(as_text=True)
    assert f'<link rel="canonical" href="https://example-recipe.site/recipes/{rid}">' in html  # 꼬리표(?utm)는 뺀다
    assert f'<meta property="og:url" content="https://example-recipe.site/recipes/{rid}">' in html
    # 사진 없는 레시피는 이름이 들어간 공유 카드 그림
    assert f'<meta property="og:image" content="https://example-recipe.site/recipes/{rid}/card.png">' in html
    home = client.get("/").get_data(as_text=True)
    assert '<meta property="og:image" content="https://example-recipe.site/static/og-image.jpg">' in home
    assert "localhost" not in html.split("</head>")[0]
    public = client.get("/?source=public&page=3&sort=made").get_data(as_text=True)
    assert '<link rel="canonical" href="https://example-recipe.site/?source=public">' in public


def test_every_page_has_share_tags(app, client, make_user, make_recipe):
    rid = make_recipe(make_user(), title="김치볶음밥")
    for path in ("/", "/?source=public", f"/recipes/{rid}", "/login", "/register", "/mix", "/pantry"):
        head = client.get(path, follow_redirects=True).get_data(as_text=True).split("</head>")[0]
        for tag in ('name="description"', 'rel="canonical"', 'property="og:title"', 'property="og:description"',
                    'property="og:image"', 'property="og:url"', 'name="twitter:card" content="summary_large_image"'):
            assert tag in head, (path, tag)


def test_recipe_without_photo_uses_default_image_and_own_text(client, make_user, make_recipe):
    rid = make_recipe(make_user(), title="들기름 비빔국수")
    head = client.get(f"/recipes/{rid}").get_data(as_text=True).split("</head>")[0]
    assert '<meta property="og:title" content="들기름 비빔국수 레시피 · 만드는 법 · 버무">' in head
    assert re.search(r'<meta property="og:description" content="설명 재료: 밥, 김치, 대파">', head)
    assert f'<meta property="og:image" content="http://localhost/recipes/{rid}/card.png">' in head  # 사진이 없으면 공유 카드
    assert '"image": ["http://localhost/static/defaults/rice.jpg"]' in client.get(f"/recipes/{rid}").get_data(as_text=True)  # 검색용은 그대로


def test_default_share_image_is_1200x630(client):
    r = client.get("/static/og-image.jpg")
    assert r.status_code == 200
    assert Image.open(io.BytesIO(r.data)).size == (1200, 630)


def test_robots_blocks_personal_pages_and_sitemap_scope(client, make_user, make_recipe):
    body = client.get("/robots.txt").get_data(as_text=True)
    for path in ("/login", "/register", "/mix", "/me", "/pantry", "/stats"):
        assert f"Disallow: {path}\n" in body
    assert "User-agent: *\nAllow: /" in body
    author = make_user()
    pub = make_recipe(author, title="공개")
    xml = client.get("/sitemap.xml").get_data(as_text=True)
    locs = re.findall(r"<loc>([^<]+)</loc>", xml)
    assert locs == ["http://localhost/", "http://localhost/recipes", "http://localhost/recipes?source=ai", "http://localhost/?source=public",
                    f"http://localhost/recipes/{pub}", f"http://localhost/cooks/{author}"]
    assert xml.count("<lastmod>") == 4  # 첫 화면·둘러보기(커뮤니티 레시피가 있음) + 레시피 1개 + 작성자 1명. 공공 레시피가 없으면 생략


def test_healthz_reads_nothing_from_db_even_when_logged_in(app, client, make_user, monkeypatch):
    make_user()
    login(client)  # 로그인 쿠키가 있어도 사용자 정보를 읽지 않는다

    def no_db(*_a, **_k):
        raise AssertionError("healthz 가 DB 를 썼어요")
    from app import extensions
    monkeypatch.setattr(extensions.db.session, "execute", no_db)
    monkeypatch.setattr(extensions.db.session, "get", no_db)
    monkeypatch.setattr(extensions.db.session, "scalar", no_db)
    r = client.get("/healthz")
    assert r.status_code == 200 and r.get_data(as_text=True) == "ok"


def _head_values(html):
    head = html.split("</head>")[0]
    get = lambda pat: re.search(pat, head).group(1)  # noqa: E731
    return (get(r"<title>([^<]*)</title>"), get(r'<meta name="description" content="([^"]*)"'),
            get(r'<meta property="og:title" content="([^"]*)"'), get(r'<meta property="og:description" content="([^"]*)"'))


def test_titles_and_descriptions_fit_naver_limits(app, client, make_user, make_recipe):
    """네이버 서치어드바이저 권장 길이: 제목 40자, 설명 80자 이내"""
    a = make_user()
    long_title = "할머니 비법 매콤달콤 고추장 돼지 불고기 덮밥"
    rid = make_recipe(a, title=long_title, origin="ai_mix")
    with app.app_context():
        r = db.session.get(Recipe, rid)
        r.description = "아주 긴 설명 " * 30
        r.sources = [RecipeSource(position=1, source_title="고추장 불고기 덮밥 정식", source_author="요리왕"),
                     RecipeSource(position=2, source_title="간장 돼지 불고기 덮밥 정식", source_author="민수")]
        db.session.commit()
    for path in ("/", "/?source=public", f"/recipes/{rid}", "/login", "/pantry"):
        title, desc, og_title, og_desc = _head_values(client.get(path).get_data(as_text=True))
        assert 0 < len(title) <= 40, (path, title)
        assert 0 < len(desc) <= 80, (path, desc)
        assert (og_title, og_desc) == (title, desc)
    title, *_ = _head_values(client.get(f"/recipes/{rid}").get_data(as_text=True))
    assert title.startswith(long_title)
    public_title, public_desc, *_ = _head_values(client.get("/?source=public").get_data(as_text=True))
    assert public_title.startswith("공공 레시피") and "식품의약품안전처" in public_desc


def test_favicon_is_real_file_for_search(client):
    """구글 검색 결과의 사이트 아이콘: data: 주소가 아닌 실제 파일, /favicon.ico 도 열림, 로봇이 막히지 않음"""
    html = client.get("/").get_data(as_text=True)
    assert 'rel="icon" href="data:' not in html
    assert '<link rel="icon" href="/favicon.ico" sizes="48x48">' in html
    assert 'href="/static/icons/favicon-192.png" type="image/png" sizes="192x192"' in html
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.data[:4] == b"\x00\x00\x01\x00" and "max-age=604800" in r.headers["Cache-Control"]
    for path in ("/static/icons/favicon.svg", "/static/icons/favicon-96.png", "/static/icons/favicon-192.png"):
        assert client.get(path).status_code == 200
    robots = client.get("/robots.txt").get_data(as_text=True)
    assert "Disallow: /static" not in robots and "Disallow: /favicon" not in robots


def test_home_search_title_and_description(client):
    """검색 결과 제목·설명: '오늘 뭐 먹지' 고민 + 버무만의 기능(두 레시피 AI 믹스)을 앞에"""
    html = client.get("/").get_data(as_text=True)
    assert "<title>버무 · 오늘 뭐 먹지? 두 레시피를 AI가 하나로 버무려요</title>" in html
    assert '<meta property="og:title" content="버무 · 오늘 뭐 먹지? 두 레시피를 AI가 하나로 버무려요">' in html
    assert '<meta name="description" content="두 레시피를 고르면 AI가 조리법에 맞게 하나로 버무려 드립니다.' in html
    assert "냉장고 재료로 만들 요리도 찾아 보세요." in html
