"""알림 + 믹스 계보.

- 알림: 내 레시피가 다른 사람의 AI 믹스 원본으로 쓰여 그 믹스가 '공개'되면 알린다 ('내 레시피가 섞였어요').
  AI 결과는 처음에 나만 보기로 저장되므로, 공개되는 순간(공개 전환·수정·등록)에 on_public() 을 부른다.
  같은 믹스·같은 원본으로는 한 번만 알리고, 믹스가 다시 비공개가 되면 목록에서 숨긴다.
- 계보: AI 믹스의 원본이 또 믹스면 그 원본까지 거슬러 올라간 나무 (lineage), 이 레시피로 만든 믹스 목록 (mixed_from)."""
from flask import Blueprint, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from .extensions import db
from .models import Notification, Recipe, RecipeSource, utcnow

bp = Blueprint("notify", __name__)


@bp.app_template_filter("eul")
def eul(word):
    """'김치볶음밥을', '된장찌개를' 처럼 받침에 맞는 목적격 조사를 붙인다 (숫자·영어로 끝나면 '을(를)')"""
    w = (word or "").strip()
    ch = w[-1] if w else ""
    if not ("가" <= ch <= "힣"):
        return f"{w}을(를)"
    return w + ("을" if (ord(ch) - 0xAC00) % 28 else "를")

LINEAGE_DEPTH = 4   # 몇 대 위까지 거슬러 올라가 보여 줄지
MIXED_LIMIT = 12


# ---------- 알림 ----------
def on_public(recipe):
    """믹스 레시피가 공개됐을 때: 원본 작성자들에게 알림 (자기 레시피를 섞은 것은 빼고). 호출한 쪽에서 커밋."""
    if not recipe.is_public or recipe.origin != "ai_mix":
        return 0
    made = 0
    for s in recipe.sources:
        src = s.source_recipe
        if src is None or src.author_id == recipe.author_id or src.is_public_data:
            continue
        exists = db.session.scalar(db.select(Notification.id).where(
            Notification.user_id == src.author_id, Notification.kind == "mixed",
            Notification.recipe_id == recipe.id, Notification.source_recipe_id == src.id))
        if not exists:
            db.session.add(Notification(user_id=src.author_id, kind="mixed", recipe_id=recipe.id, source_recipe_id=src.id))
            made += 1
    return made


def _visible(stmt):
    """지금 공개된 믹스에 대한 알림만"""
    return stmt.join(Recipe, Recipe.id == Notification.recipe_id).where(Recipe.is_public.is_(True))


@bp.app_context_processor
def inject_unread():
    def unread_count():
        if not current_user.is_authenticated:
            return 0
        return db.session.scalar(_visible(db.select(func.count(Notification.id))).where(
            Notification.user_id == current_user.id, Notification.read_at.is_(None))) or 0
    return {"unread_count": unread_count}


@bp.route("/notifications")
@login_required
def index():
    rows = db.session.scalars(_visible(db.select(Notification)).where(Notification.user_id == current_user.id)
                              .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(50)).all()
    unread = {n.id for n in rows if n.read_at is None}
    if unread:  # 열어 보면 모두 읽음 (화면에는 이번에 새로 온 것을 표시)
        db.session.execute(db.update(Notification).where(Notification.user_id == current_user.id,
                                                         Notification.read_at.is_(None)).values(read_at=utcnow()))
        db.session.commit()
    return render_template("notifications.html", rows=rows, unread=unread)


PEEK_LIMIT = 5  # 종 팝업에 보여 줄 최근 알림 수


@bp.route("/notifications/peek")
@login_required
def peek():
    """헤더 종을 눌렀을 때 뜨는 작은 팝업: 최근 알림 몇 개 (읽음 처리는 화면이 따로 요청한다)"""
    rows = db.session.scalars(_visible(db.select(Notification)).where(Notification.user_id == current_user.id)
                              .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(PEEK_LIMIT)).all()
    return render_template("_notify_peek.html", rows=rows, unread={n.id for n in rows if n.read_at is None})


@bp.post("/notifications/read-all")
@login_required
def read_all():
    db.session.execute(db.update(Notification).where(Notification.user_id == current_user.id,
                                                     Notification.read_at.is_(None)).values(read_at=utcnow()))
    db.session.commit()
    if request.accept_mimetypes.best == "application/json":  # 팝업을 열었을 때 (화면 이동 없이)
        return jsonify(unread=0)
    return redirect(url_for("notify.index"))


# ---------- 계보 ----------
def _can_see(r):
    return r is not None and (r.is_public or (current_user.is_authenticated and r.author_id == current_user.id))


def lineage(recipe, depth=LINEAGE_DEPTH, _seen=None):
    """AI 믹스 → 원본 나무: {recipe(볼 수 있을 때), title, author, deleted, children: [...]}.
    원본이 또 믹스면 그 원본까지 (최대 depth 대). 같은 레시피가 다시 나오면 멈춘다."""
    seen = set() if _seen is None else _seen
    seen.add(recipe.id)
    kids = []
    for s in recipe.sources:
        src = s.source_recipe
        node = {"recipe": src if _can_see(src) else None, "title": s.source_title, "author": s.author_label,
                "deleted": src is None, "children": []}
        if src is not None and depth > 1 and src.origin == "ai_mix" and src.id not in seen and _can_see(src):
            node["children"] = lineage(src, depth - 1, seen)["children"]
        kids.append(node)
    return {"recipe": recipe, "title": recipe.title, "author": recipe.author_label, "deleted": False, "children": kids}


def tree_depth(node):
    return 1 + max((tree_depth(c) for c in node["children"]), default=0)


def mixed_from(recipe, limit=MIXED_LIMIT):
    """이 레시피를 원본으로 만든 공개 AI 믹스 (내 비공개 믹스도 나에게는 보인다). (목록, 전체 수)"""
    where = [RecipeSource.source_recipe_id == recipe.id, Recipe.origin == "ai_mix"]
    if current_user.is_authenticated:
        where.append(Recipe.is_public.is_(True) | (Recipe.author_id == current_user.id))
    else:
        where.append(Recipe.is_public.is_(True))
    base = db.select(Recipe).join(RecipeSource, RecipeSource.recipe_id == Recipe.id).where(*where)
    total = db.session.scalar(db.select(func.count()).select_from(base.distinct().subquery()))
    rows = db.session.scalars(base.distinct().order_by(Recipe.created_at.desc(), Recipe.id.desc()).limit(limit)).all()
    return rows, total
