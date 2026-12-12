"""버무(레시피를 버무리다) - Flask 앱을 만드는 곳 (application factory). 처음 이름은 '레시피 믹스'."""
import os
import re
import sqlite3
from datetime import timedelta
from urllib.parse import urlsplit

from flask import Flask, flash, redirect, render_template, request, url_for
from flask_wtf.csrf import CSRFError
from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine

try:  # .env 파일의 GEMINI_API_KEY, SECRET_KEY 등을 환경변수로 읽는다 (배포 서버에서는 환경변수를 직접 등록)
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from .config import Config, database_url
from .extensions import csrf, db, login_manager

# Render 상태 검사·모니터링 도구의 User-Agent (새 도메인으로 넘기지 않는다). 검색 로봇(Googlebot 등)은 넘긴다.
HEALTH_UA = re.compile(r"render/|health|uptime|monitor|kube-probe|cron-job", re.I)

SERVICE_NAME = "버무"
SERVICE_TAGLINE = "레시피를 버무리다"


def _upgrade_schema():
    """create_all 은 이미 있는 테이블에 새 컬럼을 추가하지 않는다.
    예전에 만든 DB(category·공공 레시피 컬럼 없음)도 그대로 쓸 수 있게 빠진 컬럼만 추가한다."""
    cols = {c["name"] for c in inspect(db.engine).get_columns("recipes")}
    with db.engine.begin() as conn:
        if "category" not in cols:
            conn.execute(text("ALTER TABLE recipes ADD COLUMN category VARCHAR(20) NOT NULL DEFAULT '기타'"))
        if "external_id" not in cols:
            conn.execute(text("ALTER TABLE recipes ADD COLUMN external_id VARCHAR(40)"))
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_recipes_external_id ON recipes (external_id)"))
        if "extra_info" not in cols:
            conn.execute(text("ALTER TABLE recipes ADD COLUMN extra_info TEXT"))
        if "main_photo_url" not in cols:  # 작성자 대표 사진 (레시피 사진 기능)
            conn.execute(text("ALTER TABLE recipes ADD COLUMN main_photo_url VARCHAR(500)"))
    # 관리자 '이용 정지' 칸. 기존 사용자는 모두 정지 안 됨(FALSE)으로 채워진다.
    user_cols = {c["name"] for c in inspect(db.engine).get_columns("users")}
    if "is_blocked" not in user_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE users ADD COLUMN is_blocked BOOLEAN NOT NULL DEFAULT FALSE"))
    if "has_password" not in user_cols:  # 카카오 로그인: 기존 회원은 모두 비밀번호가 있다(TRUE)
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE users ADD COLUMN has_password BOOLEAN NOT NULL DEFAULT TRUE"))
    # 후기 사진을 외부 저장소로 옮기면서 생긴 칸. 이미 쓰던 reviews 표에 칸만 더하므로 기존 후기·사진은 그대로다.
    review_cols = {c["name"] for c in inspect(db.engine).get_columns("reviews")}
    with db.engine.begin() as conn:
        if "photo_url" not in review_cols:
            conn.execute(text("ALTER TABLE reviews ADD COLUMN photo_url VARCHAR(500)"))
        if "photo_key" not in review_cols:
            conn.execute(text("ALTER TABLE reviews ADD COLUMN photo_key VARCHAR(200)"))
    # 방문 통계: 로봇까지 포함한 페이지 요청 수 (화면이 실제로 열린 열람 수와 비교해 걸러낸 요청을 보여 준다)
    stat_cols = {c["name"] for c in inspect(db.engine).get_columns("daily_stats")}
    if "requests" not in stat_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE daily_stats ADD COLUMN requests INTEGER NOT NULL DEFAULT 0"))
    # AI 믹스 결과를 저장할 때의 이름 (AI 가 지은 이름을 사용자가 바꿨는지)
    mix_cols = {c["name"] for c in inspect(db.engine).get_columns("mix_logs")}
    if "saved_title" not in mix_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE mix_logs ADD COLUMN saved_title VARCHAR(100) NOT NULL DEFAULT ''"))


@event.listens_for(Engine, "connect")
def _sqlite_foreign_keys(dbapi_conn, _record):
    """SQLite 는 기본으로 외래키 제약(ON DELETE CASCADE 등)을 검사하지 않으므로 연결할 때마다 켠다."""
    if isinstance(dbapi_conn, sqlite3.Connection):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


def create_app(overrides=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config["SQLALCHEMY_DATABASE_URI"] = database_url(app.instance_path)
    if os.environ.get("RENDER"):
        # 배포(Render): https 로만 접속하므로 로그인 쿠키도 https 에서만 보내고,
        # 앞단 프록시가 알려 주는 원래 주소(https)를 믿는다.
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
        app.config.update(SESSION_COOKIE_SECURE=True, REMEMBER_COOKIE_SECURE=True)
    if overrides:
        app.config.update(overrides)
    if app.config["SECRET_KEY"] == "dev-change-me" and not (app.debug or app.testing):
        app.logger.warning("SECRET_KEY 가 기본값이에요. 배포할 때는 환경변수로 꼭 바꿔 주세요.")

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "로그인이 필요한 기능이에요."
    login_manager.login_message_category = "warning"

    from . import models  # noqa: F401  (create_all 이 테이블을 알 수 있게 모델을 불러온다)
    from .account import bp as account_bp
    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .main import bp as main_bp
    from .mix import bp as mix_bp
    from .pantry import bp as pantry_bp
    from .recipes import bp as recipes_bp
    from .seo import bp as seo_bp
    from .shopping import bp as shopping_bp
    from .events import bp as events_bp
    from .share_card import bp as cards_bp
    from .stats import bp as stats_bp
    from .stats import is_admin
    from .kakao_login import bp as kakao_bp
    from .notifications import bp as notify_bp
    from .challenge import bp as challenge_bp
    for bp in (main_bp, auth_bp, recipes_bp, mix_bp, pantry_bp, stats_bp, seo_bp, admin_bp, account_bp, shopping_bp, events_bp, cards_bp,
               kakao_bp, notify_bp, challenge_bp):
        app.register_blueprint(bp)

    @login_manager.user_loader
    def load_user(user_id):
        # 저장된 값은 '번호.토큰'. 비밀번호를 바꾸면 토큰이 달라져 다른 기기의 로그인이 풀린다
        uid, _, token = str(user_id).partition(".")
        user = db.session.get(models.User, int(uid)) if uid.isdigit() else None
        if user is None or user.is_blocked or token != user.session_token:
            return None  # 정지되면 이미 로그인한 상태도 풀린다
        return user

    @app.context_processor
    def inject_globals():
        return {"SERVICE_NAME": SERVICE_NAME, "SERVICE_TAGLINE": SERVICE_TAGLINE, "is_admin": is_admin,
                "REPORT_REASONS": models.Report.REASONS}

    from .ai import CHANGE_TYPES
    from .recipe_util import format_amount, format_quantity

    @app.template_global()
    def amount(item, factor=1.0):
        """재료 수량+단위 (dict 나 Ingredient 모두)"""
        get = item.get if isinstance(item, dict) else lambda k: getattr(item, k)
        return format_amount(get("quantity"), get("unit"), factor)

    from .pairing import level_of
    from .services import recipe_image
    app.jinja_env.globals.update(format_quantity=format_quantity, CHANGE_TYPES=CHANGE_TYPES, recipe_image=recipe_image,
                                 score_level=level_of)

    @app.template_global()
    def cook_time(minutes):
        """조리 시간 글자. 공공 레시피처럼 시간 정보가 없으면(0) '시간 정보 없음'."""
        return f"{minutes}분" if minutes else "시간 정보 없음"

    @app.template_global()
    def url_with(**changes):
        """지금 주소의 검색 조건은 그대로 두고 일부만 바꾼 주소 (필터·정렬·페이지 링크용)"""
        args = request.args.to_dict(flat=False)
        if "page" not in changes:
            args.pop("page", None)
        for key, value in changes.items():
            if value in (None, "", "all", "전체", 0, "latest"):
                args.pop(key, None)
            else:
                args[key] = [value]
        return url_for(request.endpoint, **(request.view_args or {}), **args)

    @app.template_filter("kst")
    def kst(value, fmt="%Y.%m.%d"):
        """DB 의 UTC 시각 → 한국 시간 문자열"""
        return (value + timedelta(hours=9)).strftime(fmt) if value else ""

    @app.before_request
    def to_main_domain():
        """예전 주소(…onrender.com)나 www 주소로 들어오면 SITE_URL(새 도메인)의 같은 페이지로 영구 이동(301).
        검색엔진이 예전 주소에 쌓인 정보를 새 주소로 옮기고, 검은망고 등에 남은 예전 링크도 그대로 동작한다.
        SITE_URL 이 없으면 아무것도 하지 않는다. /healthz(서버 깨우기)와 화면 이동이 아닌 요청(POST 등)은 그대로 둔다."""
        site = app.config.get("SITE_URL")
        if not site or request.method not in ("GET", "HEAD") or request.path == "/healthz":
            return None
        # Render 상태 검사·모니터링 도구는 301 을 '응답 없음'으로 보고 배포를 실패 처리할 수 있으므로 그대로 200 을 준다
        if HEALTH_UA.search(request.user_agent.string or ""):
            return None
        want = (urlsplit(site).hostname or "").lower()
        host = request.host.split(":")[0].lower()
        if not want or host == want:
            return None
        if host.endswith(".onrender.com") or host == "www." + want:
            qs = request.query_string.decode("utf-8", "replace")
            return redirect(site.rstrip("/") + request.path + (f"?{qs}" if qs else ""), 301)
        return None

    @app.errorhandler(CSRFError)
    def csrf_error(_e):
        flash("요청이 만료됐어요. 페이지를 새로고침한 뒤 다시 시도해 주세요.", "danger")
        return redirect(request.referrer or url_for("main.index"))

    @app.errorhandler(413)
    def too_large(_e):
        flash("파일이 너무 커요. 사진은 한 장에 5MB까지, 한 번에 모두 합쳐 30MB까지 올릴 수 있어요.", "danger")
        return redirect(request.referrer or url_for("main.index"))

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(_e):
        db.session.rollback()
        try:
            return render_template("errors/500.html"), 500
        except Exception:  # DB 가 멈춘 경우 등 오류 화면조차 못 그리면 간단한 글만
            return ("<!doctype html><meta charset=utf-8><title>잠시 문제가 생겼어요</title>"
                    "<p style='font-family:sans-serif;padding:32px'>잠시 문제가 생겼어요. 잠시 뒤 다시 시도해 주세요. "
                    "<a href='/'>홈으로</a></p>"), 500

    with app.app_context():
        db.create_all()  # 없는 테이블만 만든다 (이미 있는 테이블·데이터는 그대로)
        _upgrade_schema()
        # 시작 준비에 쓴 DB 연결은 닫아 둔다. 실제 요청은 새 연결로 시작해야
        # 배포 서버(gunicorn)에서 연결이 꼬여 'SSL error: decryption failed' 가 나는 일을 막을 수 있다.
        db.session.remove()
        db.engine.dispose()

    return app
