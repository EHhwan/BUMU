"""계정 설정(닉네임·비밀번호 변경, 회원 탈퇴), 신고, 이용약관·개인정보 처리방침"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from wtforms.validators import ValidationError

from . import recipe_photos, storage
from .auth import _safe_next
from .extensions import db
from .forms import DeleteAccountForm, NicknameForm, PasswordChangeForm, SetPasswordForm, check_nickname
from .models import Recipe, Report, Review, SocialAccount
from .services import visible_recipe_or_404
from .stats import is_admin

bp = Blueprint("account", __name__)


# ---------- 계정 설정 ----------
def _pw_form():
    """비밀번호가 있으면 '바꾸기', 카카오로 가입해 없으면 '만들기'"""
    return PasswordChangeForm(prefix="pw") if current_user.has_password else SetPasswordForm(prefix="pw")


def _forms():
    # 세 폼에 같은 이름(password)이 있어서 prefix 로 구분한다
    return (NicknameForm(prefix="nick", nickname=current_user.nickname), _pw_form(), DeleteAccountForm(prefix="del"))


def _render(status=200, **override):
    from .kakao_login import enabled as kakao_enabled
    nick, pw, dele = _forms()
    kakao = db.session.scalar(db.select(SocialAccount).filter_by(user_id=current_user.id, provider="kakao"))
    forms = {"nick_form": nick, "pw_form": pw, "del_form": dele, "kakao": kakao, "kakao_enabled": kakao_enabled()}
    forms.update(override)
    return render_template("account/settings.html", **forms), status


@bp.route("/me/settings")
@login_required
def settings():
    return _render()


@bp.post("/me/settings/nickname")
@login_required
def change_nickname():
    form = NicknameForm(prefix="nick")
    if form.validate_on_submit():
        try:
            check_nickname(form.nickname.data, me=current_user)
        except ValidationError as e:
            form.nickname.errors = [str(e)]
    if form.errors:
        return _render(400, nick_form=form)
    if form.nickname.data == current_user.nickname:
        flash("지금 닉네임과 같아요.", "info")
        return redirect(url_for("account.settings"))
    old = current_user.nickname
    current_user.nickname = form.nickname.data
    try:
        db.session.commit()
    except IntegrityError:  # 검사와 저장 사이에 다른 사람이 먼저 가져간 경우
        db.session.rollback()
        form.nickname.errors = ["방금 다른 사람이 이 닉네임을 쓰기 시작했어요. 다른 닉네임을 골라 주세요."]
        return _render(409, nick_form=form)
    flash(f"닉네임을 ‘{old}’에서 ‘{current_user.nickname}’(으)로 바꿨어요.", "success")
    return redirect(url_for("account.settings"))


@bp.post("/me/settings/password")
@login_required
def change_password():
    form = _pw_form()
    first = not current_user.has_password
    if form.validate_on_submit() and not first:
        if not current_user.check_password(form.current.data):
            form.current.errors = ["지금 비밀번호가 맞지 않아요."]
        elif form.password.data == form.current.data:
            form.password.errors = ["지금 비밀번호와 다른 비밀번호를 입력해 주세요."]
    if form.errors:
        return _render(400, pw_form=form)
    user = current_user._get_current_object()
    user.set_password(form.password.data)
    user.has_password = True
    db.session.commit()
    if first:  # 카카오로 가입한 회원이 처음 비밀번호를 만든 경우: 아이디 로그인도 할 수 있게 됨
        login_user(user, remember=bool(request.cookies.get("remember_token")))
        flash(f"비밀번호를 만들었어요. 이제 아이디 @{user.username} 와 비밀번호로도 로그인할 수 있어요.", "success")
        return redirect(url_for("account.settings"))
    # 비밀번호가 바뀌면 로그인 토큰도 바뀐다: 이 기기는 새 토큰으로 다시 로그인하고, 다른 기기는 로그아웃된다
    login_user(user, remember=bool(request.cookies.get("remember_token")))
    flash("비밀번호를 바꿨어요. 다른 기기에서는 다시 로그인해야 해요.", "success")
    return redirect(url_for("account.settings"))


def delete_account(user):
    """회원과 그 회원이 만든 모든 것을 지운다: 레시피(재료·순서·다른 사람의 후기 포함), 후기·사진, 좋아요·즐겨찾기,
    저장한 재료, AI 결과 임시 보관, AI 사용 기록. 다른 사람의 AI 믹스에 남은 원본 이름(출처 표시)은 글자로만 남는다."""
    mine = db.select(Recipe.id).where(Recipe.author_id == user.id)
    keys = recipe_photos.user_storage_keys(user.id, mine)
    db.session.delete(user)  # 레시피는 ORM 이, 나머지(후기·좋아요·즐겨찾기 등)는 DB 의 ON DELETE CASCADE 가 지운다
    db.session.commit()
    for key in keys:
        storage.delete(key)  # 외부 저장소의 레시피·후기 사진도 정리
    return len(keys)


@bp.post("/me/delete")
@login_required
def delete():
    form = DeleteAccountForm(prefix="del")
    if is_admin():
        flash("관리자 계정은 여기서 탈퇴할 수 없어요. (관리자 설정에서 먼저 빼 주세요)", "warning")
        return redirect(url_for("account.settings"))
    if form.validate_on_submit() and current_user.has_password:  # 카카오로만 가입한 회원은 확인란만
        if not form.password.data:
            form.password.errors = ["비밀번호를 입력해 주세요."]
        elif not current_user.check_password(form.password.data):
            form.password.errors = ["비밀번호가 맞지 않아요."]
    if form.errors:
        return _render(400, del_form=form)
    user = current_user._get_current_object()
    logout_user()
    delete_account(user)
    flash("탈퇴했어요. 그동안 버무를 이용해 주셔서 고마워요.", "info")
    return redirect(url_for("main.index"))


# ---------- 신고 ----------
@bp.post("/report/<kind>/<int:target_id>")
@login_required
def report(kind, target_id):
    if kind not in Report.TARGETS:
        abort(404)
    if kind == "recipe":
        target = visible_recipe_or_404(target_id)
        owner_id, back = target.author_id, url_for("recipes.detail", recipe_id=target.id)
    else:
        target = db.session.get(Review, target_id) or abort(404)
        visible_recipe_or_404(target.recipe_id)
        owner_id, back = target.user_id, url_for("recipes.detail", recipe_id=target.recipe_id) + "#reviews"
    if owner_id == current_user.id:
        flash("내가 쓴 글은 신고할 수 없어요.", "warning")
        return redirect(back)
    reason = request.form.get("reason", "")
    if reason not in Report.REASONS:
        flash("신고 이유를 골라 주세요.", "danger")
        return redirect(back)
    exists = db.session.scalar(db.select(Report.id).filter_by(reporter_id=current_user.id, target_type=kind, target_id=target_id))
    if exists:
        flash("이미 신고했어요. 운영자가 확인하고 있어요.", "info")
        return redirect(back)
    db.session.add(Report(reporter_id=current_user.id, target_type=kind, target_id=target_id, reason=reason,
                          detail=(request.form.get("detail") or "").strip()[:300]))
    try:
        db.session.commit()
    except IntegrityError:  # 두 번 연달아 누른 경우
        db.session.rollback()
    flash("신고가 접수됐어요. 운영자가 확인한 뒤 조치할게요.", "success")
    return redirect(_safe_next(request.form.get("next")) or back)


# ---------- 약관 ----------
@bp.route("/terms")
def terms():
    return render_template("legal/terms.html")


@bp.route("/privacy")
def privacy():
    # 후기 사진 외부 저장소(Supabase)를 실제로 쓸 때만 위탁 업체 표에 넣는다
    return render_template("legal/privacy.html", photo_storage=storage.enabled())

