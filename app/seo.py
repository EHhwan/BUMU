"""검색(구글·네이버)에 잘 잡히게 하기: 레시피 페이지의 제목·설명·대표 사진·구조화 데이터(schema.org Recipe),
그리고 검색 로봇에게 알려 주는 robots.txt 와 사이트 지도(sitemap.xml)."""
from flask import Blueprint, make_response, render_template_string, url_for

from .extensions import db
from .models import Recipe
from .recipe_util import format_amount

bp = Blueprint("seo", __name__)

DEFAULT_DESCRIPTION = ("두 레시피를 AI가 조리법에 맞게 합치고, 가진 재료에 맞게 바꿔 주는 레시피 커뮤니티. "
                       "실제로 만들어 본 사람들의 별점과 후기로 순위를 매겨요.")


def _cut(text, n):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def mix_pair(r):
    """AI 믹스 레시피면 원본 두 개의 제목 ('김치볶음밥', '대파 달걀 덮밥'), 아니면 None"""
    if r.origin != "ai_mix":
        return None
    titles = [s.source_title for s in r.sources][:2]
    return titles if len(titles) == 2 else None


def recipe_seo(r, review, reviews):
    """레시피 상세 페이지의 제목·설명·대표 사진·구조화 데이터"""
    pair = mix_pair(r)
    if pair:
        title = f"{r.title} ({pair[0]} + {pair[1]} 믹스) 레시피 · 레시피 믹스"
    else:
        title = f"{r.title} 레시피 · 만드는 법 · 레시피 믹스"
    names = ", ".join(i.name for i in r.ingredients[:8])
    parts = [r.description, f"재료: {names}" if names else ""]
    if review and review.get("count"):
        parts.append(f"실제로 만들어 본 사람 {review['count']}명, 평균 {review['avg']}점.")
    description = _cut(" ".join(p for p in parts if p), 150) or DEFAULT_DESCRIPTION

    photo_id = review.get("photo") if review else None
    image = (url_for("recipes.review_photo", review_id=photo_id, _external=True) if photo_id
             else url_for("static", filename="og-cover.jpg", _external=True))

    jsonld = None
    if r.is_public:  # 비공개 레시피는 검색에 내보내지 않는다
        jsonld = {
            "@context": "https://schema.org", "@type": "Recipe", "name": r.title, "inLanguage": "ko",
            "description": _cut(r.description, 300) or description, "image": [image],
            "author": {"@type": "Person", "name": r.author.nickname},
            "datePublished": r.created_at.date().isoformat(), "recipeCategory": r.category,
            "recipeYield": f"{r.servings}인분",
            "recipeIngredient": [f"{i.name} {format_amount(i.quantity, i.unit)}".strip() for i in r.ingredients],
            "recipeInstructions": [{"@type": "HowToStep", "position": s.number, "text": s.content} for s in r.steps],
            "url": url_for("recipes.detail", recipe_id=r.id, _external=True),
        }
        if r.cook_time_min:
            jsonld["totalTime"] = f"PT{r.cook_time_min}M"
        if pair:
            jsonld["keywords"] = f"{pair[0]}, {pair[1]}, 레시피 믹스, {r.title}"
        if review and review.get("count"):
            jsonld["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": review["avg"],
                                         "ratingCount": review["count"], "bestRating": 5, "worstRating": 1}
            jsonld["review"] = [{"@type": "Review", "author": {"@type": "Person", "name": v.user.nickname},
                                 "reviewRating": {"@type": "Rating", "ratingValue": v.rating, "bestRating": 5},
                                 "reviewBody": v.comment, "datePublished": v.created_at.date().isoformat()}
                                for v in reviews[:5] if v.comment]
            if not jsonld["review"]:
                del jsonld["review"]
    return {"title": title, "description": description, "image": image, "jsonld": jsonld}


@bp.route("/robots.txt")
def robots():
    body = "\n".join([
        "User-agent: *",
        "Allow: /",
        "Disallow: /me", "Disallow: /login", "Disallow: /register", "Disallow: /logout",
        "Disallow: /stats", "Disallow: /recipes/new", "Disallow: /app", "Disallow: /healthz", "Disallow: /offline",
        "Disallow: /*/edit", "Disallow: /*?q=", "Disallow: /*&q=",
        f"Sitemap: {url_for('seo.sitemap', _external=True)}", ""])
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
    """검색 로봇에게 알려 줄 주소 목록: 첫 화면, 주요 기능, 공개된 모든 레시피 (커뮤니티 + 공공)"""
    urls = [(url_for("main.index", _external=True), None),
            (url_for("main.index", source="public", _external=True), None),
            (url_for("mix.index", _external=True), None),
            (url_for("pantry.index", _external=True), None)]
    rows = db.session.execute(db.select(Recipe.id, Recipe.updated_at).where(Recipe.is_public.is_(True))
                              .order_by(Recipe.id)).all()
    urls += [(url_for("recipes.detail", recipe_id=rid, _external=True), updated.date().isoformat())
             for rid, updated in rows]
    resp = make_response(render_template_string(SITEMAP, urls=urls))
    resp.mimetype = "application/xml"
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp

