"""여러 화면이 함께 쓰는 로직: 권한 확인, 좋아요·즐겨찾기 집계, 레시피 저장, AI 호출 제한."""
import json
from datetime import timedelta

from flask import abort, url_for
from flask_login import current_user
from sqlalchemy import func

from .extensions import db
from .models import AICall, AIDraft, Bookmark, Ingredient, Like, Recipe, RecipeSource, Review, Step, User, utcnow
from .recipe_util import guess_category

AI_LIMIT = 6         # 한 사람이
AI_WINDOW_SEC = 60   # 1분에 이 횟수까지만 AI 를 부를 수 있다 (무료 사용량 보호)


def visible_recipe_or_404(recipe_id):
    """공개 레시피이거나 내 레시피면 돌려주고, 아니면 404 (비공개 레시피가 있다는 사실도 숨긴다)."""
    r = db.session.get(Recipe, recipe_id)
    if r is None or not (r.is_public or (current_user.is_authenticated and r.author_id == current_user.id)):
        abort(404)
    return r


def own_recipe_or_403(recipe_id):
    r = visible_recipe_or_404(recipe_id)
    if not current_user.is_authenticated or r.author_id != current_user.id:
        abort(403)
    return r


def like_counts(recipe_ids):
    if not recipe_ids:
        return {}
    rows = db.session.execute(
        db.select(Like.recipe_id, func.count()).where(Like.recipe_id.in_(recipe_ids)).group_by(Like.recipe_id)
    ).all()
    return dict(rows)


def user_flags(recipe_ids):
    """현재 사용자가 좋아요·즐겨찾기한 레시피 id 집합."""
    if not current_user.is_authenticated or not recipe_ids:
        return set(), set()
    liked = set(db.session.scalars(db.select(Like.recipe_id).where(
        Like.user_id == current_user.id, Like.recipe_id.in_(recipe_ids))))
    marked = set(db.session.scalars(db.select(Bookmark.recipe_id).where(
        Bookmark.user_id == current_user.id, Bookmark.recipe_id.in_(recipe_ids))))
    return liked, marked


def card_context(recipes):
    """레시피 카드 목록에 필요한 좋아요 수·내 좋아요·내 즐겨찾기·'만들어 봤어요' 후기 요약."""
    ids = [r.id for r in recipes]
    liked, marked = user_flags(ids)
    return {"likes": like_counts(ids), "liked": liked, "marked": marked, "reviews": review_stats(ids)}


# ---------- '만들어 봤어요' 후기 ----------
# 별점순은 '베이즈 평균'으로 매긴다: 후기가 적으면 보통 점수(PRIOR_MEAN) 쪽으로 당겨서,
# 5점 1개짜리가 4.8점 30개짜리보다 위로 가지 않게 한다. 점수 = (별점 합 + C×m) / (후기 수 + C)
PRIOR_MEAN = 3.5
PRIOR_WEIGHT = 3


def not_self_review():
    """작성자가 자기 레시피에 쓴 후기는 '만들어 본 사람'·별점·인기 점수에 넣지 않는다 (스스로 순위를 올리지 않게)"""
    return Review.user_id != db.select(Recipe.author_id).where(Recipe.id == Review.recipe_id).scalar_subquery()


def review_stats(recipe_ids):
    """레시피 id → {count: 만들어 본 사람 수, avg: 평균 별점, photo_url: 대표 사진 주소 (가장 최근 사진)}
    count·avg 에는 작성자 자신의 후기를 넣지 않는다. 후기 사진은 작성자 것도 쓴다."""
    if not recipe_ids:
        return {}
    rows = db.session.execute(
        db.select(Review.recipe_id, func.count(), func.avg(Review.rating))
        .where(Review.recipe_id.in_(recipe_ids), not_self_review()).group_by(Review.recipe_id)).all()
    stats = {rid: {"count": n, "avg": round(float(avg), 1), "photo_url": None, "photo_by": None}
             for rid, n, avg in rows}
    photos = db.session.execute(
        db.select(Review.recipe_id, Review.id, Review.photo_url, User.nickname).join(User, User.id == Review.user_id)
        .where(Review.recipe_id.in_(recipe_ids), Review.has_photo.is_(True))
        .order_by(Review.updated_at.desc(), Review.id.desc())).all()
    for rid, review_id, url, nickname in photos:
        s = stats.setdefault(rid, {"count": 0, "avg": None, "photo_url": None, "photo_by": None})
        if s["photo_url"] is None:
            s["photo_url"] = url or url_for("recipes.review_photo", review_id=review_id)
            s["photo_by"] = nickname
    return stats


def review_order_columns(since=None):
    """정렬에 쓰는 (후기 수, 베이즈 점수) SQL 식. since 를 주면 그 뒤에 쓴 후기만 센다."""
    where = [Review.recipe_id == Recipe.id, Review.user_id != Recipe.author_id]  # 자기 후기는 빼고
    if since is not None:
        where.append(Review.created_at >= since)
    count = db.select(func.count(Review.id)).where(*where).correlate(Recipe).scalar_subquery()
    total = db.select(func.coalesce(func.sum(Review.rating), 0)).where(*where).correlate(Recipe).scalar_subquery()
    score = (total * 1.0 + PRIOR_WEIGHT * PRIOR_MEAN) / (count + PRIOR_WEIGHT * 1.0)
    return count, score


def like_count_column():
    return db.select(func.count(Like.user_id)).where(Like.recipe_id == Recipe.id).correlate(Recipe).scalar_subquery()


MIX_SCORE_REVIEW = 3  # 인기 점수 = '만들어 봤어요' 후기 수 × 3 + 좋아요 수 (실제로 만들어 본 것을 더 크게 친다)


def popular_mixes(limit=6):
    """첫 화면 '인기 믹스 레시피': 공개된 AI 믹스 레시피를 인기 점수 순으로. 점수가 같거나 0이면 별점, 최신 순이라
    인기 있는 믹스가 모자라면 최신 AI 믹스로 자연스럽게 채워진다. (AI 사용 안 함)"""
    n, score = review_order_columns()
    popularity = n * MIX_SCORE_REVIEW + like_count_column()
    stmt = (db.select(Recipe).where(Recipe.is_public.is_(True), Recipe.origin == "ai_mix")
            .order_by(popularity.desc(), score.desc(), Recipe.created_at.desc(), Recipe.id.desc()).limit(limit))
    return db.session.scalars(stmt).all()


def popular_this_week(limit=4):
    """첫 화면 '이번 주 인기 레시피': 최근 7일 '만들어 봤어요' 후기 수 → 별점 → 전체 후기 수 → 좋아요 → 최신 순.
    후기가 하나도 없어도 좋아요·최신 순으로 채워서 빈 화면이 되지 않게 한다. (AI 사용 안 함)"""
    week_n, week_score = review_order_columns(utcnow() - timedelta(days=7))
    all_n, _ = review_order_columns()
    stmt = (db.select(Recipe).where(Recipe.is_public.is_(True), Recipe.origin != "public")
            .order_by(week_n.desc(), week_score.desc(), all_n.desc(), like_count_column().desc(),
                      Recipe.created_at.desc(), Recipe.id.desc()).limit(limit))
    return db.session.scalars(stmt).all()


def toggle(model, recipe_id):
    """좋아요·즐겨찾기 켜기/끄기. (사용자, 레시피)가 기본키라 같은 사람은 한 번만 들어간다."""
    row = db.session.get(model, (current_user.id, recipe_id))
    if row:
        db.session.delete(row)
        on = False
    else:
        db.session.add(model(user_id=current_user.id, recipe_id=recipe_id))
        on = True
    db.session.commit()
    return on


def apply_recipe_data(recipe, data):
    """검증을 통과한 폼·AI 데이터로 레시피 내용을 채운다 (재료·순서는 통째로 교체)."""
    recipe.title = data["title"]
    recipe.description = data.get("description", "")
    recipe.category = data.get("category") or recipe.category or "기타"
    recipe.servings = data["servings"]
    recipe.cook_time_min = data["cook_time_min"]
    if "is_public" in data:
        recipe.is_public = data["is_public"]
    if recipe.id is not None:
        # 수정할 때: 예전 재료·단계를 먼저 지워야 '1단계'가 두 개가 되는 충돌(고유 번호 제약)이 나지 않는다
        recipe.ingredients.clear()
        recipe.steps.clear()
        db.session.flush()
    recipe.ingredients = [Ingredient(position=i + 1, name=x["name"], quantity=x["quantity"], unit=x["unit"])
                          for i, x in enumerate(data["ingredients"])]
    recipe.steps = [Step(number=i + 1, content=s) for i, s in enumerate(data["steps"])]
    return recipe


def ai_category(draft):
    """AI 결과의 카테고리: 믹스는 결과 요리 이름으로 정하고(예: '…감자 수프' → 국·탕·찌개), 못 정하면 첫 원본의 카테고리.
    보유 재료 맞춤은 원본과 같은 요리라 원본 카테고리 그대로."""
    first = (draft.source_list[0].get("category") if draft.source_list else None) or "기타"
    return guess_category(draft.data.get("title", ""), first) if draft.kind == "ai_mix" else first


def save_draft_as_recipe(draft, data=None, title=None):
    """AI 결과를 내 레시피로 저장. 처음에는 '나만 보기'로 저장하고, 원본 출처를 함께 기록한다.
    data 를 주면(사용자가 수정한 내용) 그 내용으로, 없으면 AI 결과 그대로 저장한다.
    title 을 주면(결과 화면에서 이름만 바꾼 경우) 그 이름으로 저장한다."""
    ai = draft.data
    if data is None:
        data = {"title": title or ai["title"], "description": ai.get("summary", ""), "servings": ai["servings"],
                "cook_time_min": ai["cook_time_min"], "ingredients": ai["ingredients"], "steps": ai["steps"],
                "category": ai_category(draft), "is_public": False}
    recipe = Recipe(author_id=draft.user_id, origin=draft.kind, is_public=False)
    apply_recipe_data(recipe, data)
    note = {k: ai.get(k) for k in ("summary", "changes", "notes", "reason", "substitutions", "still_needed") if ai.get(k)}
    note["goal"] = draft.goal
    recipe.ai_note = json.dumps(note, ensure_ascii=False)
    recipe.sources = [
        RecipeSource(position=i + 1, source_recipe_id=s["id"] if db.session.get(Recipe, s["id"]) else None,
                     source_title=s["title"][:60], source_author=s["author"][:12])
        for i, s in enumerate(draft.source_list)
    ]
    db.session.add(recipe)
    db.session.flush()
    draft.saved_recipe_id = recipe.id
    from . import events  # 순환 import 를 피해 여기서
    log = events.log_for_draft(draft.id) if draft.kind == "ai_mix" else None
    if log:
        log.saved_recipe_id = recipe.id
        log.saved_title = recipe.title[:100]
    db.session.commit()
    events.track("mix_save" if draft.kind == "ai_mix" else "pantry_save")
    return recipe


def ai_rate_limited():
    """1분 안에 AI_LIMIT 번 넘게 부르면 True. 아니면 이번 호출을 기록하고 False."""
    since = utcnow() - timedelta(seconds=AI_WINDOW_SEC)
    used = db.session.scalar(db.select(func.count(AICall.id)).where(AICall.user_id == current_user.id, AICall.at >= since))
    if used >= AI_LIMIT:
        return True
    db.session.add(AICall(user_id=current_user.id))
    db.session.commit()
    return False


def ai_error_message(err):
    text = str(err).lower()
    if "429" in text or "quota" in text or "exhausted" in text or "rate limit" in text:
        return "AI 사용량 한도에 걸렸어요. 잠시 뒤 다시 시도해 주세요."
    if "certificate" in text or "ssl" in text:
        return "네트워크의 보안 인증서 문제로 AI에 연결하지 못했어요. 학교·회사 네트워크라면 다른 네트워크(휴대폰 핫스팟 등)에서 시도해 주세요."
    if "api_key" in text or "api key" in text:
        return "AI 연결 설정(API 키)에 문제가 있어요. 관리자에게 알려 주세요."
    if "503" in text or "overloaded" in text or "unavailable" in text:
        return "AI 서버가 지금 붐벼요. 1~2분 뒤 다시 시도해 주세요."
    if "deadline" in text or "timed out" in text or "timeout" in text:
        return "AI 답이 너무 오래 걸려 멈췄어요. 다시 시도해 주세요."
    if "finish_reason" in text or "safety" in text or "quick accessor" in text:
        return "AI가 이번 요청에는 답을 만들지 못했어요. 조건을 조금 바꿔 다시 시도해 주세요."
    if "json" in text or "형식" in text or "없어요" in text or "비었" in text:
        return "AI 답의 형식이 올바르지 않아 보여 드릴 수 없어요. 다시 시도해 주세요."
    return "AI가 지금 응답하지 않아요. 잠시 뒤 다시 시도해 주세요."


def new_draft(kind, payload, sources, goal):
    draft = AIDraft(user_id=current_user.id, kind=kind, payload=json.dumps(payload, ensure_ascii=False),
                    sources=json.dumps(sources, ensure_ascii=False), goal=goal)
    db.session.add(draft)
    db.session.commit()
    return draft


def source_info(recipe):
    return {"id": recipe.id, "title": recipe.title, "author": recipe.author_label, "category": recipe.category,
            "servings": recipe.servings, "cook_time_min": recipe.cook_time_min}


# ---------- 레시피 대표 사진 ----------
# 사진이 없는 레시피는 카테고리별 기본 그림 (static/defaults/*.jpg, 800×600)
CATEGORY_IMAGES = {"밥·덮밥·볶음밥": "rice", "면": "noodle", "국·탕·찌개": "soup", "반찬": "side",
                   "구이·찜·볶음": "grill", "샐러드": "salad", "간식·디저트": "dessert", "기타": "etc"}


def default_image(category):
    return url_for("static", filename=f"defaults/{CATEGORY_IMAGES.get(category, 'etc')}.jpg")


PHOTO_LABELS = {"author": "작성자 사진", "public": "식품의약품안전처", "review": "만들어 본 사람 사진",
                "sources": "원본 레시피 사진", "default": "기본 이미지"}


def recipe_image(r, review=None):
    """카드·상세·공유 미리보기에 쓸 대표 사진과 그 출처.

    순서: 작성자가 올린 대표 사진 → 공공 레시피 완성 사진(식약처) → '만들어 봤어요' 후기 사진(가장 최근, 사용자가 올림)
          → AI 믹스면 원본 두 레시피 사진 반반 → 카테고리 기본 그림.
    돌려주는 값: {src, fallback(안 열릴 때 바꿀 기본 그림), is_default, kind, label, by(후기 사진 올린 사람), split}
    split 은 원본 두 레시피 사진일 때만 [{src, fallback, title}, {…}]."""
    fallback = default_image(r.category)
    out = {"src": fallback, "fallback": fallback, "is_default": True, "kind": "default", "by": None, "split": None}
    if r.main_photo_url:
        out.update(src=r.main_photo_url, is_default=False, kind="author")
    elif r.public_image:
        out.update(src=r.public_image, is_default=False, kind="public")
    elif review and review.get("photo_url"):
        out.update(src=review["photo_url"], is_default=False, kind="review", by=review.get("photo_by"))
    elif r.origin == "ai_mix" and len(r.sources) >= 2:
        halves = []
        for s in r.sources[:2]:
            src = s.source_recipe if s.source_recipe and s.source_recipe.is_public else None
            halves.append({"src": (src.main_photo_url or src.public_image if src else "") or "", "title": s.source_title,
                           "fallback": default_image(src.category if src else r.category)})
        if any(h["src"] for h in halves):  # 원본 중 하나라도 실제 사진이 있을 때만 (둘 다 없으면 기본 그림 하나)
            for h in halves:
                h["is_default"] = not h["src"]
                h["src"] = h["src"] or h["fallback"]
            out.update(kind="sources", split=halves)
    out["label"] = PHOTO_LABELS[out["kind"]]
    return out
