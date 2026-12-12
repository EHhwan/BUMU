"""검색(구글·네이버)에 잘 잡히게 하기: 레시피 페이지의 제목·설명·대표 사진·구조화 데이터(schema.org Recipe),
그리고 검색 로봇에게 알려 주는 robots.txt 와 사이트 지도(sitemap.xml)."""
from flask import Blueprint, current_app, make_response, render_template_string, request, url_for
from sqlalchemy import func

from .extensions import db
from .models import Recipe, User
from .recipe_util import format_amount
from .services import recipe_image

bp = Blueprint("seo", __name__)



def site_url():
    """사이트 주소 (끝에 / 없음). 환경변수 SITE_URL 을 쓰고, 없으면 지금 요청이 들어온 주소를 쓴다.
    배포 주소를 코드에 적어 두지 않기 위해서다 (주소가 바뀌어도 환경변수만 고치면 된다)."""
    return (current_app.config.get("SITE_URL") or request.url_root).rstrip("/")


@bp.app_template_global()
def abs_url(endpoint, **values):
    """검색 로봇·공유 미리보기용 전체 주소: SITE_URL + url_for(...)"""
    return site_url() + url_for(endpoint, **values)


@bp.app_template_global()
def canonical_url():
    """이 페이지의 대표 주소. 검색어·정렬·페이지 같은 조건은 빼고, 공공 레시피 칸만 구분한다."""
    if request.endpoint in ("main.index", "main.browse") and request.args.get("source") == "public":
        return abs_url("main.index", source="public")
    if request.endpoint in ("main.index", "main.browse") and request.args.get("source") == "ai":
        return abs_url("main.browse", source="ai")
    return site_url() + request.path

# 네이버 서치어드바이저 권장: 제목 40자, 설명 80자 이내 (구글 검색 결과에서도 잘리지 않는 길이)
TITLE_MAX = 40
DESC_MAX = 80
SERVICE = "버무"
DEFAULT_DESCRIPTION = "두 레시피를 고르면 AI가 조리법에 맞게 하나로 버무려 드립니다. 만들어 본 사람들의 별점으로 고르고, 냉장고 재료로 만들 요리도 찾아 보세요."


def _cut(text, n):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def mix_pair(r):
    """AI 믹스 레시피면 원본 두 개의 제목 ('김치볶음밥', '대파 달걀 덮밥'), 아니면 None"""
    if r.origin != "ai_mix":
        return None
    titles = [s.source_title for s in r.sources][:2]
    return titles if len(titles) == 2 else None


REAL_PHOTOS = ("author", "public", "review")  # 실제 완성 사진 (원본 반반·기본 그림이 아닌 것)


def recipe_seo(r, review, reviews):
    """레시피 상세 페이지의 제목·설명·대표 사진·구조화 데이터"""
    pair = mix_pair(r)
    # 40자 안에 들어가는 것 중 가장 자세한 제목을 쓴다
    if pair:
        mix = f"{pair[0]} + {pair[1]} 믹스"
        options = [f"{r.title} ({mix}) 레시피 · {SERVICE}", f"{r.title} ({mix}) 레시피", f"{r.title} 레시피 · {mix}"]
    else:
        options = [f"{r.title} 레시피 · 만드는 법 · {SERVICE}"]
    options += [f"{r.title} 레시피 · {SERVICE}", f"{r.title} 레시피"]
    title = next((t for t in options if len(t) <= TITLE_MAX), _cut(options[-1], TITLE_MAX))
    names = ", ".join(i.name for i in r.ingredients[:8])
    parts = [r.description, f"재료: {names}" if names else ""]
    if review and review.get("count"):
        parts.append(f"실제로 만들어 본 사람 {review['count']}명, 평균 {review['avg']}점.")
    description = _cut(" ".join(p for p in parts if p), DESC_MAX) or DEFAULT_DESCRIPTION

    # 대표 사진: 작성자 사진 → 공공 레시피 완성 사진 → 후기 사진 → 카테고리 기본 그림 (카드·상세와 같은 사진)
    img = recipe_image(r, review)
    src = img["src"] if img["kind"] in REAL_PHOTOS else img["fallback"]  # 원본 반반 사진은 공유용으로 쓰지 않음
    image = src if src.startswith("http") else site_url() + src

    jsonld = None
    if r.is_public:  # 비공개 레시피는 검색에 내보내지 않는다
        jsonld = {
            "@context": "https://schema.org", "@type": "Recipe", "name": r.title, "inLanguage": "ko",
            "description": _cut(r.description, 300) or description, "image": [image],
            "author": ({"@type": "Organization", "name": r.author_label} if r.is_house
                       else {"@type": "Person", "name": r.author_label}),
            "datePublished": r.created_at.date().isoformat(), "recipeCategory": r.category,
            "recipeYield": f"{r.servings}인분",
            "recipeIngredient": [f"{i.name} {format_amount(i.quantity, i.unit)}".strip() for i in r.ingredients],
            "recipeInstructions": [{"@type": "HowToStep", "position": s.number, "text": s.content} for s in r.steps],
            "url": abs_url("recipes.detail", recipe_id=r.id),
        }
        if r.cook_time_min:
            jsonld["totalTime"] = f"PT{r.cook_time_min}M"
        if pair:
            jsonld["keywords"] = f"{pair[0]}, {pair[1]}, {SERVICE}, AI 레시피 믹스, {r.title}"
        if review and review.get("count"):
            jsonld["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": review["avg"],
                                         "ratingCount": review["count"], "bestRating": 5, "worstRating": 1}
            jsonld["review"] = [{"@type": "Review", "author": {"@type": "Person", "name": v.user.nickname},
                                 "reviewRating": {"@type": "Rating", "ratingValue": v.rating, "bestRating": 5},
                                 "reviewBody": v.comment, "datePublished": v.created_at.date().isoformat()}
                                for v in [x for x in reviews if x.user_id != r.author_id][:5] if v.comment]
            if not jsonld["review"]:
                del jsonld["review"]
    # 링크 미리보기(og:image): 실제 완성 사진(식약처·만들어 본 사람)이 있으면 그 사진, 없으면 이름·궁합이 들어간 공유 카드
    card = abs_url("cards.card", recipe_id=r.id)
    og = image if img["kind"] in REAL_PHOTOS else card
    return {"title": title, "description": description, "image": image, "og_image": og, "card": card, "jsonld": jsonld}


@bp.route("/favicon.ico")
def favicon():
    """검색 결과(구글 등) 주소 옆 작은 아이콘: 로봇은 사이트 맨 위 /favicon.ico 와 <link rel="icon"> 의 실제 파일을 읽는다
    (data: 주소로 넣은 아이콘은 읽지 않아 지구본으로 나옴)"""
    resp = current_app.send_static_file("favicon.ico")
    resp.cache_control.public = True
    resp.cache_control.max_age = 7 * 24 * 3600
    return resp


@bp.route("/robots.txt")
def robots():
    body = "\n".join([
        "User-agent: *",
        "Allow: /",
        # 로그인해야 쓰거나 사람마다 결과가 다른 개인용 페이지는 검색에서 뺀다
        "Disallow: /login", "Disallow: /register", "Disallow: /logout", "Disallow: /me",
        "Disallow: /mix", "Disallow: /ai/", "Disallow: /pantry", "Disallow: /api/",
        "Disallow: /recipes/new", "Disallow: /*/edit", "Disallow: /stats",
        "Disallow: /app", "Disallow: /healthz", "Disallow: /offline",
        "Disallow: /*?q=", "Disallow: /*&q=",
        f"Sitemap: {abs_url('seo.sitemap')}", ""])
    resp = make_response(body)
    resp.mimetype = "text/plain"
    return resp


SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{%- for loc, lastmod in urls %}
<url><loc>{{ loc }}</loc>{% if lastmod %}<lastmod>{{ lastmod }}</lastmod>{% endif %}</url>
{%- endfor %}
</urlset>
"""


@bp.route("/sitemap.xml")
def sitemap():
    """검색 로봇에게 알려 줄 주소 목록 (DB 에서 그때그때 만든다): 첫 화면, 공공 레시피 목록, 공개된 모든 레시피 상세.
    lastmod 는 그 페이지 내용이 마지막으로 바뀐 날짜: 목록은 그 목록에 있는 레시피 중 가장 최근에 바뀐 날."""
    def newest(*where):
        d = db.session.scalar(db.select(func.max(Recipe.updated_at)).where(Recipe.is_public.is_(True), *where))
        return d.date().isoformat() if d else None

    urls = [(abs_url("main.index"), newest(Recipe.origin != "public")),
            (abs_url("main.browse"), newest(Recipe.origin == "user")),
            (abs_url("main.browse", source="ai"), newest(Recipe.origin.in_(Recipe.AI_ORIGINS))),
            (abs_url("main.index", source="public"), newest(Recipe.origin == "public"))]
    rows = db.session.execute(db.select(Recipe.id, Recipe.updated_at).where(Recipe.is_public.is_(True))
                              .order_by(Recipe.id)).all()
    urls += [(abs_url("recipes.detail", recipe_id=rid), updated.date().isoformat()) for rid, updated in rows]
    # 직접 쓴 레시피를 공개한 작성자 페이지 (운영자 AI 레시피·공공 레시피 작성자는 페이지가 없다)
    cooks = db.session.execute(
        db.select(Recipe.author_id, func.max(Recipe.updated_at)).join(User, User.id == Recipe.author_id)
        .where(Recipe.is_public.is_(True), Recipe.origin == "user", User.is_blocked.is_(False))
        .group_by(Recipe.author_id).order_by(Recipe.author_id)).all()
    urls += [(abs_url("main.cook", user_id=uid), updated.date().isoformat()) for uid, updated in cooks]
    resp = make_response(render_template_string(SITEMAP, urls=urls))
    resp.mimetype = "application/xml"
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp

