"""관리자 화면 (ADMIN_USERNAMES 계정만): 모니터링 대시보드, 레시피·후기 정리, 사용자 이용 정지.
관리자가 아니면 이런 화면이 있다는 것도 알리지 않도록 404 를 돌려준다."""
import os
from collections import Counter
from datetime import datetime, time, timedelta

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from . import notifications, public_recipes, recipe_photos, storage
from .extensions import db
from .models import AICall, GuestAICall, Like, Recipe, Report, Review, User, utcnow
from .recipe_util import guess_category
from .stats import is_admin

bp = Blueprint("admin", __name__, url_prefix="/admin")
PER_PAGE = 50


@bp.before_request
def admin_only():
    if not is_admin():
        abort(404)


def _kst_day_start(days_ago=0):
    kst_today = (utcnow() + timedelta(hours=9)).date() - timedelta(days=days_ago)
    return datetime.combine(kst_today, time()) - timedelta(hours=9), kst_today


def _count(model, *where):
    return db.session.scalar(db.select(func.count()).select_from(model).where(*where)) or 0


def _back(default):
    nxt = request.form.get("next") or ""
    return redirect(nxt if nxt.startswith("/admin") else default)


# ---------- 대시보드 ----------
@bp.route("/")
def dashboard():
    today, _ = _kst_day_start()
    today_counts = {
        "signups": _count(User, User.created_at >= today),
        "recipes": _count(Recipe, Recipe.created_at >= today, Recipe.origin != "public"),
        "reviews": _count(Review, Review.created_at >= today),
        "ai_member": _count(AICall, AICall.at >= today),
        "ai_guest": _count(GuestAICall, GuestAICall.at >= today),
    }
    # 최근 7일 AI 사용 (회원 / 비로그인 체험) — Gemini 무료 한도를 어디서 쓰는지
    week_start, week_first = _kst_day_start(6)
    member_days = Counter(((t + timedelta(hours=9)).date()) for t in db.session.scalars(
        db.select(AICall.at).where(AICall.at >= week_start)))
    guest_days = Counter(((t + timedelta(hours=9)).date()) for t in db.session.scalars(
        db.select(GuestAICall.at).where(GuestAICall.at >= week_start)))
    days = [week_first + timedelta(days=i) for i in range(7)][::-1]
    ai_week = [{"day": d, "member": member_days.get(d, 0), "guest": guest_days.get(d, 0)} for d in days]
    ai_peak = max((r["member"] + r["guest"] for r in ai_week), default=0)
    # 오늘 AI 를 많이 쓴 회원 (남용 확인)
    top_ai = db.session.execute(
        db.select(User, func.count(AICall.id).label("n")).join(AICall, AICall.user_id == User.id)
        .where(AICall.at >= today).group_by(User.id).order_by(func.count(AICall.id).desc()).limit(5)).all()
    # 공공 레시피 상태
    public = {
        "total": public_recipes.public_count(),
        "outdated": public_recipes.outdated_count(),
        "with_photo": _count(Recipe, Recipe.origin == "public", Recipe.extra_info.contains('"image": "https')),
        "updated": db.session.scalar(db.select(func.max(Recipe.updated_at)).where(Recipe.origin == "public")),
    }
    totals = {"users": _count(User), "blocked": _count(User, User.is_blocked.is_(True)),
              "community": _count(Recipe, Recipe.origin != "public"),
              "ai": _count(Recipe, Recipe.origin.in_(Recipe.AI_ORIGINS)),
              "reviews": _count(Review), "photo_reviews": _count(Review, Review.has_photo.is_(True))}
    cfg = current_app.config
    settings = [  # 값은 보여 주지 않고 '설정됨/없음'만
        ("Gemini API 키", bool(os.environ.get("GEMINI_API_KEY"))),
        ("공공 레시피 인증키", bool(os.environ.get("FOODSAFETY_API_KEY"))),
        ("후기 사진 저장소 (Supabase)", storage.enabled()),
        ("사이트 주소 (SITE_URL)", bool(cfg.get("SITE_URL"))),
        ("구글 서치 콘솔 확인", bool(cfg.get("GOOGLE_SITE_VERIFICATION"))),
        ("네이버 서치어드바이저 확인", bool(cfg.get("NAVER_SITE_VERIFICATION"))),
    ]
    totals["reports"] = _count(Report, Report.resolved_at.is_(None))
    recent_reviews = db.session.scalars(db.select(Review).order_by(Review.created_at.desc()).limit(5)).all()
    recent_recipes = db.session.scalars(db.select(Recipe).where(Recipe.origin != "public")
                                        .order_by(Recipe.created_at.desc()).limit(5)).all()
    from .main import front_combos  # 순환 import 를 피해 여기서
    combos = front_combos(WARM_COMBOS, personal=False)
    return render_template("admin/dashboard.html", tab="dashboard", today_counts=today_counts, ai_week=ai_week,
                           ai_peak=ai_peak, top_ai=top_ai, public=public, totals=totals, settings=settings,
                           recent_reviews=recent_reviews, recent_recipes=recent_recipes, combos=combos)


WARM_COMBOS = 6  # 첫 화면에 보일 수 있는 추천 조합 후보 수 (첫 화면은 이 중 결과가 준비된 것부터 3개)


@bp.post("/combos/warm")
def warm_combo():
    """추천 조합 하나의 AI 결과를 미리 만들어 둔다. 그러면 손님이 첫 화면에서 그 조합을 누를 때 기다림 없이 바로 결과.
    한 번에 하나씩 (AI 한 번 ≈ 10~20초)."""
    from . import ai, mix_cache
    from .services import ai_error_message
    a = db.session.get(Recipe, request.form.get("a", type=int) or 0)
    b = db.session.get(Recipe, request.form.get("b", type=int) or 0)
    if not a or not b or not a.is_public or not b.is_public or a.id == b.id:
        abort(400)
    servings = a.servings or 2
    if mix_cache.ready(a, b, "", servings):
        flash("이미 결과가 준비된 조합이에요.", "info")
        return redirect(url_for("admin.dashboard") + "#combos")
    try:
        result = ai.mix_recipes(a, b, "", servings)
    except ai.AIUnavailable as e:
        flash(ai_error_message(e), "danger")
        return redirect(url_for("admin.dashboard") + "#combos")
    mix_cache.put(a, b, "", servings, result)
    flash(f"‘{a.title} + {b.title}’ 결과를 만들어 뒀어요: {result['title']}", "success")
    return redirect(url_for("admin.dashboard") + "#combos")


# ---------- 레시피 ----------
RECIPE_KINDS = {"community": "커뮤니티 전체", "ai": "AI 레시피", "user": "직접 작성", "private": "나만 보기"}


@bp.route("/recipes")
def recipes():
    kind = request.args.get("kind", "community")
    kind = kind if kind in RECIPE_KINDS else "community"
    q = request.args.get("q", "").strip()[:40]
    stmt = db.select(Recipe).where(Recipe.origin != "public")
    if kind == "ai":
        stmt = stmt.where(Recipe.origin.in_(Recipe.AI_ORIGINS))
    elif kind == "user":
        stmt = stmt.where(Recipe.origin == "user")
    elif kind == "private":
        stmt = stmt.where(Recipe.is_public.is_(False))
    if q:
        stmt = stmt.join(User, User.id == Recipe.author_id).where(or_(
            Recipe.title.contains(q), User.nickname.contains(q), User.username.contains(q.lower())))
    page = db.paginate(stmt.order_by(Recipe.created_at.desc(), Recipe.id.desc()), page=request.args.get("page", 1, type=int),
                       per_page=PER_PAGE, error_out=False)
    ids = [r.id for r in page.items]
    likes = dict(db.session.execute(db.select(Like.recipe_id, func.count()).where(Like.recipe_id.in_(ids))
                                    .group_by(Like.recipe_id)).all()) if ids else {}
    reviews = dict(db.session.execute(db.select(Review.recipe_id, func.count()).where(Review.recipe_id.in_(ids))
                                      .group_by(Review.recipe_id)).all()) if ids else {}
    return render_template("admin/recipes.html", tab="recipes", page=page, kinds=RECIPE_KINDS, kind=kind, q=q,
                           likes=likes, reviews=reviews)


@bp.post("/recipes/<int:recipe_id>/visibility")
def recipe_visibility(recipe_id):
    r = db.session.get(Recipe, recipe_id) or abort(404)
    r.is_public = not r.is_public
    notifications.on_public(r)
    db.session.commit()
    flash(f"‘{r.title}’ 을(를) {'공개' if r.is_public else '나만 보기(비공개)'}로 바꿨어요.", "success")
    return _back(url_for("admin.recipes"))


@bp.post("/recipes/<int:recipe_id>/delete")
def recipe_delete(recipe_id):
    r = db.session.get(Recipe, recipe_id) or abort(404)
    if r.origin == "public":
        abort(400)  # 공공 레시피는 다시 가져오면 생기므로 여기서 지우지 않는다
    keys = recipe_photos.storage_keys(db.select(Recipe.id).where(Recipe.id == r.id))
    title = r.title
    db.session.delete(r)
    db.session.commit()
    for key in keys:
        storage.delete(key)
    flash(f"‘{title}’ 레시피를 삭제했어요. (사진 {len(keys)}장도 함께 정리)", "info")
    return _back(url_for("admin.recipes"))


@bp.post("/recipes/recategorize")
def recipes_recategorize():
    """예전 AI 믹스는 첫 원본의 카테고리를 그대로 받아서 틀린 경우가 있다 (예: 감자 수프가 '반찬').
    결과 요리 이름으로 다시 정한다. 사용자가 카테고리를 직접 바꾼 레시피(첫 원본과 다른 카테고리)는 건드리지 않는다."""
    changed = []
    for r in db.session.scalars(db.select(Recipe).where(Recipe.origin == "ai_mix")):
        first = r.sources[0].source_recipe if r.sources else None
        if first is None or r.category != first.category:
            continue
        new = guess_category(r.title, r.category)
        if new != r.category:
            changed.append(f"{r.title}: {r.category} → {new}")
            r.category = new
    db.session.commit()
    if changed:
        flash(f"AI 믹스 {len(changed)}개의 카테고리를 다시 정했어요. " + " / ".join(changed[:5]) + (" …" if len(changed) > 5 else ""),
              "success")
    else:
        flash("다시 정할 AI 믹스가 없어요.", "info")
    return redirect(url_for("admin.recipes", kind="ai"))


# ---------- 후기 ----------
@bp.route("/reviews")
def reviews():
    photo_only = request.args.get("photo") == "1"
    stmt = db.select(Review)
    if photo_only:
        stmt = stmt.where(Review.has_photo.is_(True))
    page = db.paginate(stmt.order_by(Review.created_at.desc(), Review.id.desc()), page=request.args.get("page", 1, type=int),
                       per_page=PER_PAGE, error_out=False)
    return render_template("admin/reviews.html", tab="reviews", page=page, photo_only=photo_only)


@bp.post("/reviews/<int:review_id>/delete")
def review_delete(review_id):
    v = db.session.get(Review, review_id) or abort(404)
    key = v.photo_key
    db.session.delete(v)
    db.session.commit()
    storage.delete(key)
    flash("후기를 삭제했어요.", "info")
    return _back(url_for("admin.reviews"))


# ---------- 신고 ----------
@bp.route("/reports")
def reports():
    """처리 전 신고를 먼저, 같은 대상에 여러 건이면 한 줄씩 그대로 보여 준다. 대상이 이미 지워졌으면 '삭제됨'."""
    show_all = request.args.get("all") == "1"
    stmt = db.select(Report)
    if not show_all:
        stmt = stmt.where(Report.resolved_at.is_(None))
    page = db.paginate(stmt.order_by(Report.resolved_at.is_not(None), Report.created_at.desc(), Report.id.desc()),
                       page=request.args.get("page", 1, type=int), per_page=PER_PAGE, error_out=False)
    ids = {"recipe": set(), "review": set()}
    for rep in page.items:
        ids[rep.target_type].add(rep.target_id)
    recipes = {r.id: r for r in db.session.scalars(db.select(Recipe).where(Recipe.id.in_(ids["recipe"])))} if ids["recipe"] else {}
    reviews = {v.id: v for v in db.session.scalars(db.select(Review).where(Review.id.in_(ids["review"])))} if ids["review"] else {}
    open_count = _count(Report, Report.resolved_at.is_(None))
    return render_template("admin/reports.html", tab="reports", page=page, recipes=recipes, reviews=reviews,
                           show_all=show_all, open_count=open_count)


@bp.post("/reports/<int:report_id>/resolve")
def report_resolve(report_id):
    """처리 완료 표시. 같은 대상의 다른 신고도 함께 처리 완료로 (내용을 지웠거나 문제없다고 판단한 경우)."""
    rep = db.session.get(Report, report_id) or abort(404)
    now = utcnow()
    same = db.session.scalars(db.select(Report).where(Report.target_type == rep.target_type, Report.target_id == rep.target_id,
                                                      Report.resolved_at.is_(None))).all()
    for x in same:
        x.resolved_at = now
    db.session.commit()
    flash(f"신고 {len(same)}건을 처리 완료로 표시했어요.", "info")
    return _back(url_for("admin.reports"))


# ---------- 사용자 ----------
def _protected(user):
    """정지할 수 없는 계정: 관리자 본인·다른 관리자·공공 레시피 계정"""
    admins = current_app.config.get("ADMIN_USERNAMES") or set()
    return user.id == current_user.id or user.username in admins or user.username == public_recipes.PUBLIC_USERNAME


@bp.route("/users")
def users():
    q = request.args.get("q", "").strip()[:40]
    blocked = request.args.get("blocked") == "1"
    stmt = db.select(User).where(User.username != public_recipes.PUBLIC_USERNAME)
    if q:
        stmt = stmt.where(or_(User.username.contains(q.lower()), User.nickname.contains(q)))
    if blocked:
        stmt = stmt.where(User.is_blocked.is_(True))
    page = db.paginate(stmt.order_by(User.created_at.desc(), User.id.desc()), page=request.args.get("page", 1, type=int),
                       per_page=PER_PAGE, error_out=False)
    ids = [u.id for u in page.items]
    today, _ = _kst_day_start()

    def per_user(model, col, *where):
        if not ids:
            return {}
        return dict(db.session.execute(db.select(col, func.count()).where(col.in_(ids), *where).group_by(col)).all())
    counts = {"recipes": per_user(Recipe, Recipe.author_id), "reviews": per_user(Review, Review.user_id),
              "ai": per_user(AICall, AICall.user_id), "ai_today": per_user(AICall, AICall.user_id, AICall.at >= today)}
    return render_template("admin/users.html", tab="users", page=page, q=q, blocked=blocked, counts=counts,
                           protected=_protected)


@bp.post("/users/<int:user_id>/block")
def user_block(user_id):
    u = db.session.get(User, user_id) or abort(404)
    if _protected(u):
        flash("이 계정은 정지할 수 없어요.", "warning")
        return _back(url_for("admin.users"))
    u.is_blocked = not u.is_blocked
    db.session.commit()
    flash(f"{u.nickname}({u.username}) 계정을 {'이용 정지했어요. 바로 로그아웃되고 다시 로그인할 수 없어요' if u.is_blocked else '정지 해제했어요'}.",
          "success")
    return _back(url_for("admin.users"))
