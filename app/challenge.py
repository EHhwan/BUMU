"""주간 믹스 챌린지: 운영자가 주제(예: '이번 주 재료: 두부')와 기간을 정하면, 회원이 그 기간에 만든 공개 AI 믹스로 참가한다.
순위는 참가작이 받은 좋아요 + '만들어 봤어요'(작성자 자신 제외) × 3. 우승은 운영자가 고른다.

아직 당첨자에게 줄 보상이 없어서 기본은 '준비 중'이다: CHALLENGE_OPEN 환경변수를 켜기 전까지
일반 사용자에게는 챌린지 버튼을 누르면 '준비 중' 안내만 보이고, 운영자는 미리 보고 주제를 만들어 둘 수 있다."""
from datetime import timedelta

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from .extensions import db
from .models import Challenge, ChallengeEntry, Like, Recipe, Review
from .services import card_context, not_self_review
from .stats import is_admin, today_kst

bp = Blueprint("challenge", __name__)

REWARD_TEXT = "준비 중이에요. 보상이 정해지면 이 화면과 알림으로 알려 드릴게요."


def is_open():
    return bool(current_app.config.get("CHALLENGE_OPEN"))


def can_view():
    return is_open() or is_admin()


@bp.app_context_processor
def inject_challenge():
    return {"challenge_open": is_open}


def current_challenge(today=None):
    today = today or today_kst()
    return db.session.scalar(db.select(Challenge).where(Challenge.starts_on <= today, Challenge.ends_on >= today)
                             .order_by(Challenge.starts_on.desc(), Challenge.id.desc()).limit(1))


def ranked_entries(ch):
    """참가작 순위: 좋아요 + 만들어 봤어요×3 (자기 후기 제외), 같으면 먼저 참가한 순"""
    likes = db.select(func.count(Like.user_id)).where(Like.recipe_id == Recipe.id).correlate(Recipe).scalar_subquery()
    made = (db.select(func.count(Review.id)).where(Review.recipe_id == Recipe.id, not_self_review())
            .correlate(Recipe).scalar_subquery())
    score = likes + made * 3
    rows = db.session.execute(
        db.select(ChallengeEntry, Recipe, score.label("score")).join(Recipe, Recipe.id == ChallengeEntry.recipe_id)
        .where(ChallengeEntry.challenge_id == ch.id, Recipe.is_public.is_(True))
        .order_by(ChallengeEntry.is_winner.desc(), score.desc(), ChallengeEntry.created_at, ChallengeEntry.id)).all()
    return [{"entry": e, "recipe": r, "score": s} for e, r, s in rows]


def eligible_mixes(ch, user_id):
    """참가할 수 있는 내 레시피: 챌린지 기간에 만든 공개 AI 믹스 중 아직 참가하지 않은 것"""
    start, end = ch.window()
    entered = db.select(ChallengeEntry.recipe_id).where(ChallengeEntry.challenge_id == ch.id)
    return db.session.scalars(db.select(Recipe).where(
        Recipe.author_id == user_id, Recipe.origin == "ai_mix", Recipe.is_public.is_(True),
        Recipe.created_at >= start, Recipe.created_at < end, Recipe.id.not_in(entered))
        .order_by(Recipe.created_at.desc())).all()


@bp.route("/challenge")
def index():
    if not can_view():
        return render_template("challenge/soon.html"), 200
    ch = current_challenge()
    past = db.session.scalars(db.select(Challenge).where(Challenge.ends_on < today_kst())
                              .order_by(Challenge.ends_on.desc()).limit(8)).all()
    ctx = {"ch": ch, "past": past, "preview": not is_open(), "reward": REWARD_TEXT}
    if ch:
        entries = ranked_entries(ch)
        ctx.update(entries=entries, mine=eligible_mixes(ch, current_user.id) if current_user.is_authenticated else [],
                   days_left=(ch.ends_on - today_kst()).days, **card_context([x["recipe"] for x in entries]))
    return render_template("challenge/index.html", **ctx)


@bp.route("/challenge/<int:challenge_id>")
def past(challenge_id):
    if not can_view():
        return render_template("challenge/soon.html"), 200
    ch = db.session.get(Challenge, challenge_id) or abort(404)
    entries = ranked_entries(ch)
    return render_template("challenge/past.html", ch=ch, entries=entries, preview=not is_open(),
                           **card_context([x["recipe"] for x in entries]))


@bp.post("/challenge/<int:challenge_id>/enter")
@login_required
def enter(challenge_id):
    if not can_view():
        abort(404)
    ch = db.session.get(Challenge, challenge_id) or abort(404)
    today = today_kst()
    if not (ch.starts_on <= today <= ch.ends_on):
        flash("참가 기간이 아니에요.", "warning")
        return redirect(url_for("challenge.index"))
    recipe_id = request.form.get("recipe_id", type=int)
    allowed = {r.id for r in eligible_mixes(ch, current_user.id)}
    if recipe_id not in allowed:
        flash("이 챌린지 기간에 만든 내 공개 AI 믹스로만 참가할 수 있어요.", "warning")
        return redirect(url_for("challenge.index"))
    db.session.add(ChallengeEntry(challenge_id=ch.id, recipe_id=recipe_id, user_id=current_user.id))
    db.session.commit()
    flash("챌린지에 참가했어요! 좋아요와 ‘만들어 봤어요’를 많이 받을수록 위로 올라가요.", "success")
    return redirect(url_for("challenge.index") + "#entries")


@bp.post("/challenge/entries/<int:entry_id>/withdraw")
@login_required
def withdraw(entry_id):
    e = db.session.get(ChallengeEntry, entry_id)
    if e is None or e.user_id != current_user.id:
        abort(404)
    db.session.delete(e)
    db.session.commit()
    flash("참가를 취소했어요.", "info")
    return redirect(url_for("challenge.index") + "#entries")


# ---------- 운영자: 주제 만들기 · 우승 고르기 ----------
@bp.route("/admin/challenges", methods=["GET", "POST"])
def admin():
    if not is_admin():
        abort(404)
    if request.method == "POST":
        title = " ".join(request.form.get("title", "").split())[:60]
        description = request.form.get("description", "").strip()[:300]
        try:
            from datetime import date
            starts = date.fromisoformat(request.form.get("starts_on", ""))
            ends = date.fromisoformat(request.form.get("ends_on", "")) if request.form.get("ends_on") else starts + timedelta(days=6)
        except ValueError:
            starts = ends = None
        if not title or starts is None or ends < starts:
            flash("주제와 기간(시작일 ≤ 마감일)을 확인해 주세요.", "danger")
        else:
            db.session.add(Challenge(title=title, description=description, starts_on=starts, ends_on=ends))
            db.session.commit()
            flash(f"‘{title}’ 챌린지를 만들었어요 ({starts} ~ {ends}).", "success")
        return redirect(url_for("challenge.admin"))
    rows = db.session.scalars(db.select(Challenge).order_by(Challenge.starts_on.desc()).limit(20)).all()
    return render_template("admin/challenges.html", tab="challenges", rows=rows, today=today_kst(),
                           ranked={c.id: ranked_entries(c) for c in rows[:6]}, open=is_open())


@bp.post("/admin/challenges/entries/<int:entry_id>/winner")
def admin_winner(entry_id):
    if not is_admin():
        abort(404)
    e = db.session.get(ChallengeEntry, entry_id) or abort(404)
    e.is_winner = not e.is_winner
    db.session.commit()
    flash("우승으로 표시했어요." if e.is_winner else "우승 표시를 뺐어요.", "success")
    return redirect(url_for("challenge.admin"))


@bp.post("/admin/challenges/<int:challenge_id>/delete")
def admin_delete(challenge_id):
    if not is_admin():
        abort(404)
    ch = db.session.get(Challenge, challenge_id) or abort(404)
    db.session.delete(ch)
    db.session.commit()
    flash(f"‘{ch.title}’ 챌린지를 지웠어요. (참가작 레시피는 그대로)", "info")
    return redirect(url_for("challenge.admin"))
