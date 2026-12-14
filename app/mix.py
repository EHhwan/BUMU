"""AI 레시피 믹스 + AI 결과 미리보기·비교·저장 (보유 재료 추천 결과도 같은 미리보기 화면을 쓴다)

로그인하지 않은 사람도 공개 레시피 2개로 믹스를 체험할 수 있다 (하루 횟수 제한, guest.py).
체험 결과를 저장하려고 로그인·가입하면 그 결과가 내 AI 결과로 옮겨져 그대로 이어진다."""
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import selectinload

from . import ai, events, guest, mix_cache
from .extensions import db
from .models import AIDraft, Recipe
from .pairing import pair_score, partners
from .recipe_util import TITLE_MAX
from .services import (ai_error_message, ai_rate_limited, default_image, new_draft, recipe_image, save_draft_as_recipe,
                       source_info)

bp = Blueprint("mix", __name__)

MAX_MIX_SERVINGS = 10
MAX_PUBLIC_IN_LIST = 60
GOAL_EXAMPLES = [
    ("부드러운 맛", "자극적인 맛은 줄이고, 부드럽고 순한 맛으로 만들어 주세요."),
    ("간단한 조리", "조리 단계를 줄여 20분 안에 만들 수 있게 해 주세요."),
    ("두 요리의 특징 살리기", "두 레시피의 대표 재료와 맛이 한 요리에서 함께 느껴지게 해 주세요."),
    ("한 그릇 요리", "반찬 없이 한 그릇으로 먹을 수 있는 요리로 만들어 주세요."),
]


def _mix_candidates(extra_ids=()):
    """조합할 수 있는 레시피 목록. 다른 사람의 레시피는 커뮤니티 레시피를 먼저, 공공 레시피는 일부만 보여 준다.
    (공공 레시피가 1,000개가 넘어 전부 보여 주면 화면이 무거워진다. 다른 공공 레시피는 상세 화면의 '이 레시피와 조합'으로 고른다.)"""
    own = db.session.scalars(db.select(Recipe).options(selectinload(Recipe.ingredients))
                             .where(Recipe.author_id == current_user.id).order_by(Recipe.created_at.desc())).all()
    others_visible = (Recipe.is_public.is_(True), Recipe.author_id != current_user.id)
    community = db.session.scalars(db.select(Recipe).options(selectinload(Recipe.ingredients)).where(*others_visible, Recipe.origin != "public")
                                   .order_by(Recipe.created_at.desc()).limit(200)).all()
    public = db.session.scalars(db.select(Recipe).options(selectinload(Recipe.ingredients)).where(*others_visible, Recipe.origin == "public")
                                .order_by(Recipe.id).limit(MAX_PUBLIC_IN_LIST)).all()
    others = community + public
    # 상세 화면에서 고른 레시피가 목록에 없으면(공공 레시피 등) 맨 앞에 넣는다
    listed = {r.id for r in others}
    for rid in extra_ids:
        if rid and rid not in listed:
            r = db.session.get(Recipe, rid)
            if r and r.is_public and r.author_id != current_user.id:
                others.insert(0, r)
    return own, others


def _pairing_ctx(a, b, pool):
    """화면에 보여 줄 예상 궁합: 지금 고른 A·B 의 궁합, A 와 잘 맞는 짝꿍 5개, 목록 전체의 궁합 점수"""
    if not a:
        return {"pair": None, "partners": [], "scores": {}}
    top, scores = partners(a, pool)
    return {"pair": pair_score(a, b) if b else None, "partners": top, "scores": scores}


def _pick(candidates, recipe_id):
    by_id = {r.id: r for r in candidates}
    return by_id.get(recipe_id) or (candidates[0] if candidates else None)


def _guest_candidates(extra_ids=()):
    """로그인하지 않은 사람이 고를 수 있는 레시피: 커뮤니티 공개 레시피 + 공공 레시피 일부 (+ 상세에서 고른 레시피)"""
    community = db.session.scalars(db.select(Recipe).options(selectinload(Recipe.ingredients)).where(Recipe.is_public.is_(True), Recipe.origin != "public")
                                   .order_by(Recipe.created_at.desc()).limit(200)).all()
    public = db.session.scalars(db.select(Recipe).options(selectinload(Recipe.ingredients)).where(Recipe.is_public.is_(True), Recipe.origin == "public")
                                .order_by(Recipe.id).limit(MAX_PUBLIC_IN_LIST)).all()
    pool = community + public
    listed = {r.id for r in pool}
    for rid in extra_ids:
        if rid and rid not in listed:
            r = db.session.get(Recipe, rid)
            if r and r.is_public:
                pool.insert(0, r)
    return pool


def _guest_index():
    """로그인하지 않은 사람의 믹스 체험. 레시피 A·B 를 공개 레시피에서 고르고, 결과는 GuestDraft 로 보관한다."""
    values = request.values
    a_id, b_id = values.get("own", type=int), values.get("other", type=int)
    pool = _guest_candidates([b_id, a_id])
    by_id = {r.id: r for r in pool}
    b = by_id.get(b_id) or (pool[1] if len(pool) > 1 else None)
    a = by_id.get(a_id) if a_id != (b.id if b else None) else None
    a = a or next((r for r in pool if not b or r.id != b.id), None)
    goal = values.get("goal", "").strip()[:300]
    servings = min(MAX_MIX_SERVINGS, max(1, values.get("servings", type=int) or (a.servings if a else 2)))
    ctx = dict(own=a, other=b, own_list=pool, other_list=pool, goal=goal, servings=servings, guest=True,
               remaining=guest.remaining_today(), daily_limit=guest.GUEST_DAILY_LIMIT,
               max_servings=MAX_MIX_SERVINGS, goal_examples=GOAL_EXAMPLES, **_pairing_ctx(a, b, pool))

    if request.method == "POST":
        if not a or not b or a.id == b.id or a.id != a_id or b.id != b_id:
            flash("조합할 레시피 두 개를 서로 다르게 골라 주세요.", "danger")
            return render_template("mix/index.html", **ctx), 400
        events.track("mix_run")
        cached = mix_cache.get(a, b, goal, servings)
        if cached:  # 같은 조합을 누군가 이미 만들었으면 AI 를 부르지 않고 바로 (체험 횟수도 쓰지 않음)
            d = guest.new_guest_draft(cached, [source_info(a), source_info(b)], goal)
            events.log_mix(a, b, goal, servings, cached, True, guest_draft_id=d.id)
            flash("같은 조합으로 만든 결과가 있어서 바로 불러왔어요.", "info")
            return redirect(url_for("mix.guest_draft", gid=d.id, t=d.token))
        call_id, why = guest.try_use()
        if why == "daily":
            ctx["remaining"] = 0
            flash(f"로그인 없이 체험은 하루 {guest.GUEST_DAILY_LIMIT}번까지예요. 무료로 가입하면 계속 만들 수 있고, "
                  "만든 결과를 내 레시피로 저장할 수도 있어요.", "warning")
            return render_template("mix/index.html", **ctx, limit_reached=True), 429
        if why == "busy":
            flash("지금 체험하는 사람이 많아요. 1분 뒤에 다시 시도하거나, 가입하고 이용해 주세요.", "warning")
            return render_template("mix/index.html", **ctx), 429
        try:
            result = ai.mix_recipes(a, b, goal, servings)
        except ai.AIUnavailable as e:
            guest.refund(call_id)
            flash(ai_error_message(e), "danger")
            return render_template("mix/index.html", **ctx), 503
        mix_cache.put(a, b, goal, servings, result)
        d = guest.new_guest_draft(result, [source_info(a), source_info(b)], goal)
        events.log_mix(a, b, goal, servings, result, False, guest_draft_id=d.id)
        return redirect(url_for("mix.guest_draft", gid=d.id, t=d.token))
    return render_template("mix/index.html", **ctx)  # '믹스 화면 열기'는 화면이 실제로 열린 신호(/stats/hit)에서 센다


@bp.route("/mix", methods=["GET", "POST"])
def index():
    if not current_user.is_authenticated:
        return _guest_index()
    values = request.values
    own_list, other_list = _mix_candidates([values.get("other", type=int)])
    own = _pick(own_list, values.get("own", type=int))
    other = _pick(other_list, values.get("other", type=int))
    goal = values.get("goal", "").strip()[:300]
    servings = min(MAX_MIX_SERVINGS, max(1, values.get("servings", type=int) or (own.servings if own else 2)))
    ctx = dict(own=own, other=other, own_list=own_list, other_list=other_list, goal=goal, servings=servings,
               max_servings=MAX_MIX_SERVINGS, goal_examples=GOAL_EXAMPLES, **_pairing_ctx(own, other, other_list))

    if request.method == "POST":
        # 화면에서 고른 id 가 내 레시피·다른 사람의 공개 레시피가 맞는지 서버에서 다시 확인한다
        if not own or own.id != values.get("own", type=int) or not other or other.id != values.get("other", type=int):
            flash("조합할 레시피를 다시 골라 주세요.", "danger")
            return render_template("mix/index.html", **ctx), 400
        events.track("mix_run")
        cached = mix_cache.get(own, other, goal, servings)
        if cached:  # 같은 조합은 AI 를 부르지 않고 바로 (사용 횟수 제한에도 세지 않음)
            draft = new_draft("ai_mix", cached, [source_info(own), source_info(other)], goal)
            events.log_mix(own, other, goal, servings, cached, True, user_id=current_user.id, draft_id=draft.id)
            flash("같은 조합으로 만든 결과가 있어서 바로 불러왔어요.", "info")
            return redirect(url_for("mix.draft", draft_id=draft.id))
        if ai_rate_limited():
            flash("AI를 너무 자주 불렀어요. 1분 뒤에 다시 시도해 주세요.", "warning")
            return render_template("mix/index.html", **ctx), 429
        try:
            result = ai.mix_recipes(own, other, goal, servings)
        except ai.AIUnavailable as e:
            flash(ai_error_message(e), "danger")
            return render_template("mix/index.html", **ctx), 503
        mix_cache.put(own, other, goal, servings, result)
        draft = new_draft("ai_mix", result, [source_info(own), source_info(other)], goal)
        events.log_mix(own, other, goal, servings, result, False, user_id=current_user.id, draft_id=draft.id)
        return redirect(url_for("mix.draft", draft_id=draft.id))
    return render_template("mix/index.html", **ctx)  # '믹스 화면 열기'는 화면이 실제로 열린 신호(/stats/hit)에서 센다


@bp.get("/mix/quick")
def quick():
    """첫 화면 '오늘의 추천 조합'을 눌렀을 때: 미리 만들어 둔 AI 결과가 있으면 기다림 없이 바로 결과 화면으로,
    없으면 두 레시피가 골라진 믹스 화면으로 (거기서 '만들기'). AI 를 부르지 않고, 손님 체험 횟수도 쓰지 않는다."""
    from .stats import BOT_UA
    a = db.session.get(Recipe, request.args.get("a", type=int) or 0)
    b = db.session.get(Recipe, request.args.get("b", type=int) or 0)
    me = current_user.id if current_user.is_authenticated else None
    seen = lambda r: r is not None and (r.is_public or (me and r.author_id == me))  # noqa: E731
    if not seen(a) or not seen(b) or a.id == b.id:
        return redirect(url_for("mix.index"))
    servings = min(MAX_MIX_SERVINGS, max(1, a.servings or 2))
    cached = mix_cache.get(a, b, "", servings) if not BOT_UA.search(request.user_agent.string or "") else None
    if not cached:
        return redirect(url_for("mix.index", own=a.id, other=b.id))
    events.track("mix_quick")
    srcs = [source_info(a), source_info(b)]
    if me:
        d = new_draft("ai_mix", cached, srcs, "")
        events.log_mix(a, b, "", servings, cached, True, user_id=me, draft_id=d.id)
        return redirect(url_for("mix.draft", draft_id=d.id))
    d = guest.new_guest_draft(cached, srcs, "")
    events.log_mix(a, b, "", servings, cached, True, guest_draft_id=d.id)
    return redirect(url_for("mix.guest_draft", gid=d.id, t=d.token))


@bp.route("/mix/pairing")
def pairing():
    """레시피를 고를 때마다 화면이 부르는 예상 궁합 (AI 사용 없음).
    a: 기준 레시피(A), b: 고른 레시피(B, 선택). 볼 수 있는 레시피만 계산한다."""
    if current_user.is_authenticated:
        own_list, pool = _mix_candidates([request.args.get("b", type=int)])
        visible = {r.id: r for r in own_list + pool}
    else:
        pool = _guest_candidates([request.args.get("a", type=int), request.args.get("b", type=int)])
        visible = {r.id: r for r in pool}
    a, b = visible.get(request.args.get("a", type=int)), visible.get(request.args.get("b", type=int))
    if a is None:
        abort(404)
    ctx = _pairing_ctx(a, b, pool)
    return jsonify(pair=ctx["pair"], scores=ctx["scores"],
                   partners=[{"id": r.id, "title": r.title, "meta": f"{r.author_label} · {r.servings}인분",
                              **res} for r, res in ctx["partners"]])


def _my_draft_or_404(draft_id):
    d = db.session.get(AIDraft, draft_id)
    if d is None or d.user_id != current_user.id:
        abort(404)
    return d


def _result_ctx(d, log):
    """결과 화면 위쪽: 원본 레시피 사진(반반), 예상 궁합. 원본이 지워졌거나 비공개면 카테고리 기본 그림"""
    recs = []
    for s in d.source_list:
        r = db.session.get(Recipe, s.get("id")) if s.get("id") else None
        if r and not (r.is_public or (current_user.is_authenticated and r.author_id == current_user.id)):
            r = None
        recs.append((s, r))
    images = []
    for s, r in recs:
        if r:
            img = recipe_image(r)
            images.append({"src": img["src"], "fallback": None if img["is_default"] else img["fallback"]})
        else:
            images.append({"src": default_image(s.get("category")), "fallback": None})
    pair = pair_score(recs[0][1], recs[1][1]) if len(recs) == 2 and recs[0][1] and recs[1][1] else None
    return {"images": images[:2], "pair": pair, "log": log, "goal_examples": GOAL_EXAMPLES, "title_max": TITLE_MAX}


@bp.route("/ai/drafts/<int:draft_id>")
@login_required
def draft(draft_id):
    d = _my_draft_or_404(draft_id)
    log = events.log_for_draft(d.id) if d.kind == "ai_mix" else None
    return render_template("ai/draft.html", d=d, data=d.data, sources=d.source_list,
                           vote_url=url_for("mix.draft_vote", draft_id=d.id), **_result_ctx(d, log))


@bp.route("/ai/drafts/<int:draft_id>/compare")
@login_required
def draft_compare(draft_id):
    d = _my_draft_or_404(draft_id)
    if d.kind != "ai_mix":
        abort(404)
    data = d.data
    return render_template("ai/compare.html", changes=data.get("changes", []), sources=d.source_list, result=data,
                           back_url=url_for("mix.draft", draft_id=d.id), back_label="결과로 돌아가기", draft=d)


@bp.post("/ai/drafts/<int:draft_id>/save")
@login_required
def draft_save(draft_id):
    d = _my_draft_or_404(draft_id)
    if d.saved_recipe_id and db.session.get(Recipe, d.saved_recipe_id):
        flash("이 AI 결과는 이미 저장했어요.", "info")
        return redirect(url_for("recipes.detail", recipe_id=d.saved_recipe_id))
    title = " ".join(request.form.get("title", "").split())  # 결과 화면에서 바꾼 이름 (안 바꿨으면 AI 이름 그대로 온다)
    if len(title) > TITLE_MAX:
        flash(f"요리 이름은 {TITLE_MAX}자까지 쓸 수 있어요.", "danger")
        return redirect(url_for("mix.draft", draft_id=d.id))
    recipe = save_draft_as_recipe(d, title=title or None)
    flash("나만 보기로 저장했어요. 확인한 뒤 커뮤니티에 공개할 수 있어요.", "success")
    return redirect(url_for("recipes.detail", recipe_id=recipe.id))


# ---------- 로그인하지 않은 체험 결과 (주소의 t= 를 아는 사람만 볼 수 있다) ----------

def _guest_or_404(gid):
    d = guest.guest_draft_or_none(gid, request.args.get("t", ""))
    if d is None:
        abort(404)
    return d


def _claim_url(d):
    return url_for("mix.guest_claim", gid=d.id, t=d.token)


@bp.route("/ai/try/<int:gid>")
def guest_draft(gid):
    d = _guest_or_404(gid)
    if current_user.is_authenticated:  # 이미 로그인했다면 바로 내 결과로 옮겨서 이어 간다
        return redirect(_claim_url(d))
    return render_template("ai/draft.html", d=d, data=d.data, sources=d.source_list, guest=True,
                           claim_url=_claim_url(d), vote_url=url_for("mix.guest_vote", gid=d.id),
                           compare_url=url_for("mix.guest_compare", gid=d.id, t=d.token),
                           **_result_ctx(d, events.log_for_guest(d.id)))


@bp.route("/ai/try/<int:gid>/compare")
def guest_compare(gid):
    d = _guest_or_404(gid)
    data = d.data
    return render_template("ai/compare.html", changes=data.get("changes", []), sources=d.source_list, result=data,
                           back_url=url_for("mix.guest_draft", gid=d.id, t=d.token), back_label="결과로 돌아가기",
                           draft=None, claim_url=_claim_url(d))


@bp.route("/ai/try/<int:gid>/claim")
@login_required
def guest_claim(gid):
    """체험 결과를 저장하려고 로그인·가입한 뒤 돌아오는 곳: 결과를 내 AI 결과로 옮기고 그 화면으로 보낸다.
    (같은 주소를 다시 열면 이미 옮긴 결과로 간다. 다른 사람이 옮긴 결과는 열 수 없다.)"""
    d = _guest_or_404(gid)
    if d.claimed_draft_id:
        mine = db.session.get(AIDraft, d.claimed_draft_id)
        if mine is None or mine.user_id != current_user.id:
            abort(404)
        return redirect(url_for("mix.draft", draft_id=mine.id))
    mine = AIDraft(user_id=current_user.id, kind="ai_mix", payload=d.payload, sources=d.sources, goal=d.goal)
    db.session.add(mine)
    db.session.flush()
    d.claimed_draft_id = mine.id
    log = events.log_for_guest(d.id)
    if log:  # 체험 기록을 이 회원의 결과로 이어 붙인다 (저장·평가가 같은 줄에 쌓이게)
        log.draft_id, log.user_id = mine.id, current_user.id
    db.session.commit()
    flash("방금 만든 조합 결과를 이어서 볼 수 있어요. 확인한 뒤 내 레시피로 저장하세요.", "success")
    return redirect(url_for("mix.draft", draft_id=mine.id))


# ---------- 결과 평가 👍👎 (데이터 쌓기) ----------
def _vote(log, back):
    vote = request.form.get("vote", type=int)
    if log is None or vote not in (1, -1):
        abort(404)
    now = events.set_vote(log, vote)
    if request.accept_mimetypes.best == "application/json":
        return jsonify(vote=now, message="고마워요! 다음 추천에 반영할게요." if now else "평가를 취소했어요.")
    flash("평가 고마워요! 다음 추천에 반영할게요." if now else "평가를 취소했어요.", "success")
    return redirect(back)


@bp.post("/ai/drafts/<int:draft_id>/vote")
@login_required
def draft_vote(draft_id):
    d = _my_draft_or_404(draft_id)
    return _vote(events.log_for_draft(d.id), url_for("mix.draft", draft_id=d.id))


@bp.post("/ai/try/<int:gid>/vote")
def guest_vote(gid):
    d = guest.guest_draft_or_none(gid, request.form.get("t", ""))
    if d is None:
        abort(404)
    return _vote(events.log_for_guest(d.id), url_for("mix.guest_draft", gid=d.id, t=d.token))
