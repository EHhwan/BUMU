"""카카오 로그인 (OAuth 2.0 인가 코드 방식).

흐름: /auth/kakao/start → 카카오 동의 화면 → /auth/kakao/callback?code=…&state=…
      → 이미 연결된 카카오 계정이면 로그인, 처음이면 닉네임·약관 동의(/auth/kakao/signup) 뒤 가입.
계정 설정에서 기존 계정에 카카오를 연결·해제할 수 있다 (mode=link).

받는 정보는 카카오 회원번호 하나뿐이다. 닉네임·이메일·프로필 사진 같은 동의 항목은 요청하지 않는다.
설정(환경변수): KAKAO_REST_KEY (REST API 키), KAKAO_CLIENT_SECRET (보안 설정에서 Client Secret 을 켠 경우만).
카카오 개발자 콘솔의 Redirect URI 에 {SITE_URL}/auth/kakao/callback 을 등록해야 한다."""
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user
from sqlalchemy.exc import IntegrityError

from .auth import _safe_next
from .extensions import db
from .forms import KakaoSignupForm
from .models import SocialAccount, User
from .seo import site_url

bp = Blueprint("kakao", __name__, url_prefix="/auth/kakao")

AUTHORIZE_URL = "https://kauth.kakao.com/oauth/authorize"
TOKEN_URL = "https://kauth.kakao.com/oauth/token"
ME_URL = "https://kapi.kakao.com/v2/user/me"
TIMEOUT_SEC = 10
PENDING_SEC = 600  # 카카오 동의 후 닉네임을 정하기까지 기다리는 시간


class KakaoError(Exception):
    pass


def enabled():
    return bool(current_app.config.get("KAKAO_REST_KEY"))


def _redirect_uri():
    return site_url() + url_for("kakao.callback")


def _request(method, url, data=None, headers=None):
    """카카오 API 호출 (테스트에서는 이 함수를 가짜로 바꾼다)"""
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method, headers={
        "Content-Type": "application/x-www-form-urlencoded;charset=utf-8", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:  # noqa: S310 (카카오 주소만)
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raise KakaoError(f"HTTP {e.code}: {e.read()[:200]!r}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise KakaoError(str(e)) from None


def _kakao_id(code):
    """인가 코드 → 카카오 회원번호"""
    cfg = current_app.config
    data = {"grant_type": "authorization_code", "client_id": cfg["KAKAO_REST_KEY"],
            "redirect_uri": _redirect_uri(), "code": code}
    if cfg.get("KAKAO_CLIENT_SECRET"):
        data["client_secret"] = cfg["KAKAO_CLIENT_SECRET"]
    token = _request("POST", TOKEN_URL, data).get("access_token")
    if not token:
        raise KakaoError("access_token 없음")
    uid = _request("GET", ME_URL, headers={"Authorization": f"Bearer {token}"}).get("id")
    if not uid:
        raise KakaoError("회원번호 없음")
    return str(uid)


def _account(uid):
    return db.session.scalar(db.select(SocialAccount).filter_by(provider="kakao", provider_uid=uid))


def _new_username():
    """카카오로 가입한 회원의 아이디 (사람이 입력하지 않으므로 겹치지 않는 임의 값)"""
    while True:
        name = f"kakao_{secrets.token_hex(5)}"
        if not db.session.scalar(db.select(User.id).filter_by(username=name)):
            return name


def _done(user, message):
    if user.is_blocked:
        flash("이용이 정지된 계정이에요. 문의가 있으면 운영자에게 연락해 주세요.", "danger")
        return redirect(url_for("auth.login"))
    login_user(user, remember=True)
    flash(message, "success")
    return redirect(session.pop("kakao_next", None) or url_for("main.index"))


@bp.route("/start")
def start():
    if not enabled():
        abort(404)
    link = request.args.get("mode") == "link"
    if link and not current_user.is_authenticated:
        return redirect(url_for("auth.login"))
    if current_user.is_authenticated and not link:
        return redirect(url_for("main.mypage"))
    state = secrets.token_urlsafe(24)  # 다른 사이트가 우리 콜백을 대신 부르는 공격(CSRF) 막기
    session["kakao_state"] = state
    session["kakao_mode"] = "link" if link else "login"
    session["kakao_next"] = url_for("account.settings") if link else _safe_next(request.args.get("next"))
    query = urllib.parse.urlencode({"client_id": current_app.config["KAKAO_REST_KEY"], "redirect_uri": _redirect_uri(),
                                    "response_type": "code", "state": state})
    return redirect(f"{AUTHORIZE_URL}?{query}")


@bp.route("/callback")
def callback():
    if not enabled():
        abort(404)
    state, mode = session.pop("kakao_state", None), session.pop("kakao_mode", "login")
    back = url_for("account.settings") if mode == "link" else url_for("auth.login")
    if not state or not secrets.compare_digest(state, request.args.get("state", "")):
        flash("로그인 요청이 만료됐어요. 다시 시도해 주세요.", "warning")
        return redirect(back)
    if request.args.get("error") or not request.args.get("code"):
        flash("카카오 로그인을 취소했어요.", "info")
        return redirect(back)
    try:
        uid = _kakao_id(request.args["code"])
    except KakaoError as e:
        current_app.logger.warning("카카오 로그인 실패: %s", e)
        flash("카카오와 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.", "danger")
        return redirect(back)
    acc = _account(uid)
    if mode == "link":
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        session.pop("kakao_next", None)
        if acc and acc.user_id != current_user.id:
            flash("이 카카오 계정은 이미 다른 버무 계정에 연결되어 있어요.", "danger")
        elif acc is None:
            db.session.add(SocialAccount(user_id=current_user.id, provider="kakao", provider_uid=uid))
            db.session.commit()
            flash("카카오 계정을 연결했어요. 이제 카카오로도 로그인할 수 있어요.", "success")
        else:
            flash("이미 연결된 카카오 계정이에요.", "info")
        return redirect(url_for("account.settings"))
    if acc:
        return _done(acc.user, f"{acc.user.nickname}님, 반가워요!")
    session["kakao_pending"] = {"uid": uid, "exp": int(time.time()) + PENDING_SEC}  # 서명된 세션 쿠키라 바꿀 수 없다
    return redirect(url_for("kakao.signup"))


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    """카카오로 처음 온 사람: 닉네임을 정하고 약관에 동의하면 가입"""
    pending = session.get("kakao_pending")
    if not enabled() or not pending or pending.get("exp", 0) < time.time():
        session.pop("kakao_pending", None)
        flash("카카오 로그인을 다시 해 주세요.", "info")
        return redirect(url_for("auth.login"))
    if current_user.is_authenticated:
        return redirect(url_for("main.mypage"))
    form = KakaoSignupForm()
    if form.validate_on_submit():
        if _account(pending["uid"]):  # 그사이 다른 창에서 이미 가입한 경우
            session.pop("kakao_pending", None)
            return _done(_account(pending["uid"]).user, "이미 가입한 카카오 계정이라 로그인했어요.")
        user = User(username=_new_username(), nickname=form.nickname.data, has_password=False)
        user.set_password(secrets.token_urlsafe(32))  # 쓰지 않는 임의 비밀번호 (계정 설정에서 직접 만들 수 있다)
        db.session.add(user)
        db.session.flush()
        db.session.add(SocialAccount(user_id=user.id, provider="kakao", provider_uid=pending["uid"]))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            form.nickname.errors = ["방금 다른 사람이 이 닉네임으로 가입했어요. 다른 닉네임을 골라 주세요."]
            return render_template("auth/kakao_signup.html", form=form), 409
        session.pop("kakao_pending", None)
        return _done(user, f"{user.nickname}님, 가입을 환영해요!")
    return render_template("auth/kakao_signup.html", form=form), 400 if form.errors else 200


@bp.post("/unlink")
@login_required
def unlink():
    acc = db.session.scalar(db.select(SocialAccount).filter_by(user_id=current_user.id, provider="kakao"))
    if acc is None:
        flash("연결된 카카오 계정이 없어요.", "info")
    elif not current_user.has_password:
        flash("카카오 연결을 끊으면 로그인할 방법이 없어져요. 먼저 비밀번호를 만들어 주세요.", "warning")
    else:
        db.session.delete(acc)
        db.session.commit()
        flash("카카오 연결을 끊었어요. 이제 아이디와 비밀번호로 로그인해요.", "info")
    return redirect(url_for("account.settings"))
