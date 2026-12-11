"""레시피 등록 · 수정 · 삭제 · 상세 · 좋아요 · 즐겨찾기 · 공개 전환 · '만들어 봤어요' 후기"""
import secrets

from flask import (Blueprint, abort, current_app, flash, jsonify, make_response, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required
from markupsafe import Markup

from .auth import _safe_next
from .extensions import db
from .models import CATEGORIES, AIDraft, Bookmark, Like, Recipe, RecipePhoto, Review, ReviewPhoto
from . import ai, events, notifications, recipe_photos, storage
from .photos import PhotoError, prepare_photo
from .recipe_util import TITLE_MAX, parse_recipe_form
from .seo import recipe_seo
from .stats import is_admin
from .services import ai_category, ai_error_message, ai_rate_limited, apply_recipe_data, card_context, own_recipe_or_403, save_draft_as_recipe, toggle, visible_recipe_or_404

bp = Blueprint("recipes", __name__, url_prefix="/recipes")


def _form_from_recipe(r):
    """레시피(또는 AI 결과) → 등록 폼에 채울 값"""
    return {"title": r["title"], "description": r.get("description", ""), "category": r.get("category", "기타"),
            "servings": r["servings"], "cook_time_min": r["cook_time_min"], "ingredients": r["ingredients"],
            "steps": r["steps"], "is_public": r.get("is_public", True)}


def _recipe_dict(r):
    photos = r.step_photos
    return {"title": r.title, "description": r.description, "category": r.category, "servings": r.servings,
            "cook_time_min": r.cook_time_min, "is_public": r.is_public, "steps": [s.content for s in r.steps],
            "step_photo_ids": [photos[s.number].id if s.number in photos else None for s in r.steps],
            "ingredients": [{"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in r.ingredients]}


def _read_photos(form, files, errors):
    """사진을 먼저 검사한다. 잘못된 사진이면 errors 에 이유를 더하고 None."""
    try:
        return recipe_photos.read_uploads(form, files)
    except PhotoError as e:
        errors.append(f"{e} (다른 사진은 다시 골라 주세요)")
        return None


def _kept_step_photo_ids(form):
    """폼을 다시 보여 줄 때: 빈 단계를 뺀 단계 순서대로 원래 있던 사진 번호"""
    ids = form.getlist("step_photo")
    out = []
    for i, text in enumerate(form.getlist("step")):
        if text.strip():
            v = ids[i] if i < len(ids) else ""
            out.append(int(v) if v.strip().isdigit() else None)
    return out


def _save_photos(recipe, up):
    """글 내용을 저장한 뒤 사진을 반영한다. 저장소 업로드가 실패하면 사진만 되돌리고 알려 준다 (쓴 글은 지키기)."""
    if up is None or not (up["main"] or up["remove_main"] or up["steps"] or recipe.photos):
        return
    uploaded = []
    try:
        old_keys = recipe_photos.apply(recipe, up, uploaded)
        db.session.commit()
    except storage.StorageError as e:
        db.session.rollback()
        for key in uploaded:
            storage.delete(key)
        current_app.logger.warning("레시피 사진 업로드 실패: %s", e)
        flash("레시피는 저장했지만 사진을 올리지 못했어요. 잠시 뒤 ‘수정’에서 다시 올려 주세요.", "warning")
        return
    for key in old_keys:  # 바꾸거나 뺀 예전 사진은 저장소에서도 지운다
        storage.delete(key)


def _my_draft_or_404(draft_id):
    draft = db.session.get(AIDraft, draft_id)
    if draft is None or draft.user_id != current_user.id:
        abort(404)
    return draft


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    # AI 결과를 '수정 후 저장'하는 경우: draft 의 내용을 폼에 채워 보여 주고, 저장할 때 출처를 함께 기록한다
    draft_id = request.values.get("draft", type=int)
    draft = _my_draft_or_404(draft_id) if draft_id else None
    if draft and draft.saved_recipe_id and db.session.get(Recipe, draft.saved_recipe_id):
        flash("이 AI 결과는 이미 저장했어요.", "info")
        return redirect(url_for("recipes.detail", recipe_id=draft.saved_recipe_id))
    if request.method == "POST":
        data, errors = parse_recipe_form(request.form)
        up = _read_photos(request.form, request.files, errors)
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("recipes/form.html", values=data, draft=draft, mode="new", categories=CATEGORIES), 400
        if draft:
            recipe = save_draft_as_recipe(draft, data)
            if notifications.on_public(recipe):  # '수정 후 저장'에서 바로 공개로 저장한 경우
                db.session.commit()
            flash("AI 레시피를 내 레시피로 저장했어요. 원본 출처가 함께 표시돼요.", "success")
        else:
            recipe = apply_recipe_data(Recipe(author_id=current_user.id, origin="user"), data)
            db.session.add(recipe)
            db.session.commit()
            imported = bool(request.form.get("imported"))
            if imported:  # 붙여넣기로 채운 뒤 등록까지 했는지 (데이터 쌓기)
                events.track("recipe_import_save")
            # 하나 더: 붙여넣기로 채웠던 사람은 다음 글도 붙여 넣기 쉽게 붙여넣기 칸에 바로 커서를 둔다
            again_url = url_for("recipes.new", again="paste" if imported else None)
            if request.form.get("then") == "again":  # '등록하고 하나 더': 레시피 화면을 거치지 않고 빈 등록 화면으로
                flash(Markup('‘{}’ 레시피를 등록했어요. <a class="rm-alert-action rm-alert-action-quiet" href="{}">레시피 보기</a>').format(
                    recipe.title, url_for("recipes.detail", recipe_id=recipe.id)), "success")
                _save_photos(recipe, up)
                return redirect(again_url)
            flash(Markup('레시피를 등록했어요. <a class="rm-alert-action" href="{}">+ 하나 더 등록하기</a>').format(again_url),
                  "success")
        _save_photos(recipe, up)
        return redirect(url_for("recipes.detail", recipe_id=recipe.id))

    if draft:
        ai = draft.data
        values = _form_from_recipe({**ai, "description": ai.get("summary", ""), "is_public": False,
                                    "category": ai_category(draft)})
        renamed = " ".join(request.args.get("title", "").split())  # 결과 화면에서 이름을 바꾼 뒤 '수정 후 저장'을 누른 경우
        if renamed and len(renamed) <= TITLE_MAX:
            values["title"] = renamed
    else:
        values = {"servings": 2, "cook_time_min": 20, "category": CATEGORIES[0], "is_public": True,
                  "ingredients": [], "steps": []}
    return render_template("recipes/form.html", values=values, draft=draft, mode="new", categories=CATEGORIES,
                           again=request.args.get("again"))


@bp.get("/title-check")
@login_required
def title_check():
    """등록·수정 화면에서 요리 이름을 쓸 때 같은 이름의 레시피가 있는지 알려 준다 (막지 않고 안내만).
    same: 다른 사람이 올린 같은 이름의 공개 레시피 수, mine: 내가 이미 같은 이름으로 올린 레시피 (띄어쓰기는 무시)."""
    flat = "".join(request.args.get("title", "").split())[:TITLE_MAX]
    if len(flat) < 2:
        return jsonify(same=0, mine=[])
    skip = request.args.get("id", type=int) or 0
    same_name = db.func.replace(Recipe.title, " ", "") == flat
    same = db.session.scalar(db.select(db.func.count(Recipe.id)).where(
        same_name, Recipe.is_public.is_(True), Recipe.author_id != current_user.id, Recipe.id != skip))
    mine = db.session.execute(db.select(Recipe.id, Recipe.title).where(
        same_name, Recipe.author_id == current_user.id, Recipe.id != skip).order_by(Recipe.id.desc()).limit(3)).all()
    return jsonify(same=same or 0, mine=[{"title": t, "url": url_for("recipes.detail", recipe_id=i)} for i, t in mine])


@bp.post("/new/import")
@login_required
def import_text():
    """메모·블로그 글을 붙여 넣으면 AI 가 제목·재료(양·단위)·순서를 등록 칸에 채운다. 저장은 사용자가 확인한 뒤에."""
    text = (request.form.get("paste") or "").strip()
    empty = {"servings": 2, "cook_time_min": 20, "category": CATEGORIES[0], "is_public": True, "ingredients": [], "steps": []}
    form = lambda values, status=200, **kw: (render_template(  # noqa: E731
        "recipes/form.html", values=values, draft=None, mode="new", categories=CATEGORIES, paste=text, **kw), status)
    if len(text) < 10:
        flash("레시피 글을 10자 이상 붙여 넣어 주세요.", "danger")
        return form(empty, 400)
    if len(text) > ai.IMPORT_MAX:
        flash(f"글이 길어서 앞의 {ai.IMPORT_MAX:,}자만 읽었어요.", "info")
    if ai_rate_limited():
        flash("AI를 너무 자주 불렀어요. 1분 뒤에 다시 시도해 주세요.", "warning")
        return form(empty, 429)
    try:
        data = ai.import_recipe(text)
    except ai.NotARecipe:
        flash("레시피 글로 보이지 않아요. 재료나 만드는 법이 들어 있는 글을 붙여 넣어 주세요.", "warning")
        return form(empty, 422)
    except ai.AIUnavailable as e:
        flash(ai_error_message(e), "danger")
        return form(empty, 503)
    events.track("recipe_import")
    flash("AI가 칸을 채웠어요. 글에 없던 내용은 비워 뒀으니, 확인하고 고친 뒤 등록하세요.", "success")
    return form(data, imported=True)


@bp.route("/<int:recipe_id>")
def detail(recipe_id):
    r = visible_recipe_or_404(recipe_id)
    ctx = card_context([r])
    reviews = db.session.scalars(db.select(Review).where(Review.recipe_id == r.id)
                                 .order_by(Review.has_photo.desc(), Review.updated_at.desc()).limit(60)).all()
    mine = (db.session.scalar(db.select(Review).where(Review.recipe_id == r.id, Review.user_id == current_user.id))
            if current_user.is_authenticated else None)
    mixed, mixed_total = notifications.mixed_from(r)
    tree = notifications.lineage(r) if r.origin == "ai_mix" else None
    return render_template("recipes/detail.html", r=r, like_count=ctx["likes"].get(r.id, 0),
                           mixed=mixed, mixed_total=mixed_total, tree=tree,
                           tree_deep=tree is not None and notifications.tree_depth(tree) > 2,
                           liked=r.id in ctx["liked"], marked=r.id in ctx["marked"],
                           review=ctx["reviews"].get(r.id), reviews=reviews, my_review=mine,
                           seo=recipe_seo(r, ctx["reviews"].get(r.id), reviews),
                           is_owner=current_user.is_authenticated and r.author_id == current_user.id)


@bp.route("/<int:recipe_id>/edit", methods=["GET", "POST"])
@login_required
def edit(recipe_id):
    r = own_recipe_or_403(recipe_id)
    if request.method == "POST":
        data, errors = parse_recipe_form(request.form)
        up = _read_photos(request.form, request.files, errors)
        if errors:
            for e in errors:
                flash(e, "danger")
            data["step_photo_ids"] = _kept_step_photo_ids(request.form)
            return render_template("recipes/form.html", values=data, recipe=r, mode="edit", categories=CATEGORIES), 400
        apply_recipe_data(r, data)
        notifications.on_public(r)
        db.session.commit()
        _save_photos(r, up)
        flash("수정 내용을 저장했어요.", "success")
        return redirect(url_for("recipes.detail", recipe_id=r.id))
    return render_template("recipes/form.html", values=_recipe_dict(r), recipe=r, mode="edit", categories=CATEGORIES)


@bp.post("/<int:recipe_id>/delete")
@login_required
def delete(recipe_id):
    r = own_recipe_or_403(recipe_id)
    title = r.title
    keys = recipe_photos.storage_keys(db.select(Recipe.id).where(Recipe.id == r.id))
    db.session.delete(r)
    db.session.commit()
    for key in keys:  # 외부 저장소의 레시피·후기 사진도 정리
        storage.delete(key)
    flash(f"‘{title}’ 레시피를 삭제했어요.", "info")
    return redirect(url_for("main.mypage"))


@bp.post("/<int:recipe_id>/visibility")
@login_required
def visibility(recipe_id):
    r = own_recipe_or_403(recipe_id)
    r.is_public = not r.is_public
    notifications.on_public(r)
    db.session.commit()
    flash("커뮤니티에 공개했어요." if r.is_public else "나만 보기로 바꿨어요.", "success")
    return redirect(url_for("recipes.detail", recipe_id=r.id))


def _toggle_response(model, recipe_id, on_text, off_text):
    r = visible_recipe_or_404(recipe_id)
    on = toggle(model, r.id)
    if request.accept_mimetypes.best == "application/json":  # 화면을 다시 불러오지 않는 요청 (app.js)
        count = db.session.scalar(db.select(db.func.count()).select_from(model).where(model.recipe_id == r.id))
        return jsonify(on=on, count=count, message=on_text if on else off_text)
    flash(on_text if on else off_text, "success")
    return redirect(_safe_next(request.form.get("next")) or url_for("recipes.detail", recipe_id=r.id))


@bp.post("/<int:recipe_id>/like")
@login_required
def like(recipe_id):
    return _toggle_response(Like, recipe_id, "좋아요를 눌렀어요.", "좋아요를 취소했어요.")


@bp.post("/<int:recipe_id>/bookmark")
@login_required
def bookmark(recipe_id):
    return _toggle_response(Bookmark, recipe_id, "즐겨찾기에 추가했어요.", "즐겨찾기에서 뺐어요.")


@bp.route("/<int:recipe_id>/compare")
def compare(recipe_id):
    """저장된 AI 조합 레시피의 '원본과 비교'"""
    r = visible_recipe_or_404(recipe_id)
    info = r.ai_info
    if r.origin != "ai_mix" or not info.get("changes"):
        abort(404)
    sources = [{"id": s.source_recipe_id, "title": s.source_title, "author": s.source_author} for s in r.sources]
    result = {"title": r.title, "servings": r.servings, "cook_time_min": r.cook_time_min}
    return render_template("ai/compare.html", changes=info["changes"], sources=sources, result=result,
                           back_url=url_for("recipes.detail", recipe_id=r.id), back_label="레시피로 돌아가기", draft=None)


# ---------- '만들어 봤어요' 후기 (별점 · 사진 · 한 줄 후기) ----------

@bp.post("/<int:recipe_id>/review")
@login_required
def review(recipe_id):
    """후기 쓰기·고치기. 한 사람은 한 레시피에 하나만 (다시 쓰면 고쳐진다). 내 레시피도 직접 만들어 봤다면 쓸 수 있다."""
    r = visible_recipe_or_404(recipe_id)
    back = url_for("recipes.detail", recipe_id=r.id) + "#reviews"
    rating = request.form.get("rating", type=int)
    comment = (request.form.get("comment") or "").strip()
    if rating not in (1, 2, 3, 4, 5):
        flash("별점을 1~5점 중에서 골라 주세요.", "danger")
        return redirect(back)
    if len(comment) > 300:
        flash("후기는 300자까지 쓸 수 있어요.", "danger")
        return redirect(back)
    photo = request.files.get("photo")
    prepared = None
    if photo and photo.filename:
        try:
            prepared = prepare_photo(photo)
        except PhotoError as e:
            flash(str(e), "danger")
            return redirect(back)
    v = db.session.scalar(db.select(Review).where(Review.recipe_id == r.id, Review.user_id == current_user.id))
    is_new = v is None
    if is_new:
        v = Review(recipe_id=r.id, user_id=current_user.id)
        db.session.add(v)
    v.rating, v.comment = rating, comment
    old_key = v.photo_key
    if prepared:
        data, w, h = prepared
        if storage.enabled():  # 배포: 외부 저장소(Supabase Storage)에 올리고 주소만 저장
            db.session.flush()
            try:
                v.photo_url, v.photo_key = storage.upload(data, f"review-{v.id}-{secrets.token_hex(4)}")
            except storage.StorageError as e:
                db.session.rollback()
                current_app.logger.warning("후기 사진 업로드 실패: %s", e)
                flash("사진을 올리지 못했어요. 잠시 뒤 다시 시도해 주세요. (후기는 저장되지 않았어요)", "danger")
                return redirect(back)
            v.photo = None  # 예전에 DB 에 저장한 사진이 있으면 정리
        else:  # 개발·테스트: DB 에 저장
            if v.photo:
                v.photo.data, v.photo.width, v.photo.height = data, w, h
            else:
                v.photo = ReviewPhoto(data=data, width=w, height=h)
            v.photo_url = v.photo_key = None
        v.has_photo = True
    elif request.form.get("remove_photo") and v.has_photo:
        v.photo = None
        v.photo_url = v.photo_key = None
        v.has_photo = False
    db.session.commit()
    if old_key and old_key != v.photo_key:  # 바꾸거나 지운 예전 사진은 저장소에서도 지운다
        storage.delete(old_key)
    flash("‘만들어 봤어요’ 후기를 남겼어요. 고마워요!" if is_new else "후기를 고쳤어요.", "success")
    return redirect(back)


@bp.post("/<int:recipe_id>/review/delete")
@login_required
def review_delete(recipe_id):
    """내 후기 지우기, 또는 관리자가 부적절한 후기 지우기 (review_id 로 지정)"""
    r = visible_recipe_or_404(recipe_id)
    review_id = request.form.get("review_id", type=int)
    if review_id and is_admin():
        v = db.session.get(Review, review_id)
        if v is None or v.recipe_id != r.id:
            abort(404)
    else:
        v = db.session.scalar(db.select(Review).where(Review.recipe_id == r.id, Review.user_id == current_user.id))
        if v is None:
            abort(404)
    key = v.photo_key
    db.session.delete(v)
    db.session.commit()
    storage.delete(key)
    flash("후기를 지웠어요.", "info")
    return redirect(url_for("recipes.detail", recipe_id=r.id) + "#reviews")


@bp.route("/photos/<int:photo_id>.jpg")
def recipe_photo(photo_id):
    """작성자가 올린 레시피 사진. 볼 수 있는 레시피의 사진만."""
    p = db.session.get(RecipePhoto, photo_id)
    if p is None:
        abort(404)
    visible_recipe_or_404(p.recipe_id)
    if p.url:  # 외부 저장소에 있는 사진은 그 주소로
        return redirect(p.url)
    if not p.data:
        abort(404)
    etag = f"rp{p.id}"  # 사진을 바꾸면 새 번호가 생기므로 번호만으로 충분하다
    if request.if_none_match.contains(etag):
        return "", 304
    resp = make_response(p.data)
    resp.mimetype = "image/jpeg"
    resp.set_etag(etag)
    resp.headers["Cache-Control"] = "public, max-age=604800"
    return resp


@bp.route("/reviews/<int:review_id>/photo.jpg")
def review_photo(review_id):
    """후기 사진. 공개 레시피(또는 내 레시피)의 후기 사진만 보여 준다."""
    v = db.session.get(Review, review_id)
    if v is None or not v.has_photo:
        abort(404)
    visible_recipe_or_404(v.recipe_id)
    if v.photo_url:  # 외부 저장소에 있는 사진은 그 주소로 보낸다
        return redirect(v.photo_url)
    if v.photo is None:
        abort(404)
    etag = f"rv{v.id}-{int(v.updated_at.timestamp())}"
    if request.if_none_match.contains(etag):
        return "", 304
    resp = make_response(v.photo.data)
    resp.mimetype = "image/jpeg"
    resp.set_etag(etag)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp
