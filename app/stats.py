"""방문 통계와 홈 화면에 추가(PWA).

- 방문 통계: 하루 숫자만 더한다. 방문자는 무작위 번호 쿠키로만 구분하고
  IP·주소·사용자 정보는 저장하지 않는다. 운영자(ADMIN_USERNAMES)만 /stats 에서 본다.
  서버는 페이지 요청 수(requests)만 세고, 열람·방문자·유입 경로는 화면이 브라우저에서 실제로 열려
  /stats/hit 신호가 왔을 때만 센다. 화면을 띄우지 않는 로봇·수집기는 신호를 보내지 않아 빠진다.
- 홈 화면에 추가: manifest, 서비스 워커(/sw.js), 인터넷이 끊겼을 때 보이는 /offline 화면.
  홈 화면 아이콘은 /app 으로 열리므로 '앱으로 연 횟수'를 셀 수 있다."""
import re
import secrets
from datetime import date, datetime, time, timedelta
from urllib.parse import parse_qs, urlsplit

from flask import (Blueprint, abort, current_app, jsonify, make_response, redirect, render_template, request,
                   send_from_directory, session, url_for)
from flask_login import current_user
from sqlalchemy import func, text

from .extensions import csrf, db
from .models import AICall, AIRun, DailyStat, Recipe, Review, SourceStat, User, Visitor, utcnow

bp = Blueprint("stats", __name__)

COOKIE = "rm_vid"
STAFF_COOKIE = "rm_staff"  # 관리자로 로그인한 적 있는 브라우저 표시. 로그아웃한 뒤에도 이 브라우저는 세지 않는다
COOKIE_DAYS = 365
# 사람이 아닌 프로그램의 User-Agent. 네이버 검색 로봇(Yeti)·다음(Daum/)처럼 이름에 bot 이 없는 것도 넣는다.
# 카카오톡·네이버 앱 안 브라우저(KAKAOTALK, NAVER(inapp))는 실제 사람이라 넣지 않는다 (미리보기 수집기만 넣음).
BOT_UA = re.compile(
    r"bot|crawl|spider|slurp|preview|headless|python|curl|wget|monitor|uptime|render/|lighthouse"
    r"|yeti|daum/|daumoa|kakaotalk-scrap|externalhit|whatsapp|telegram|discord|googleother|google-inspectiontool"
    r"|mediapartners|feedfetcher|go-http-client|java/|okhttp|axios|node-fetch|scrapy|phantomjs|selenium|puppeteer"
    r"|playwright|httpclient|libwww|zgrab|masscan|nmap|nuclei|censys|netcraft|scanner|fetcher|validator",
    re.I)
SKIP_ENDPOINTS = {"stats.dashboard", "stats.offline", "static"}


def today_kst():
    """통계는 한국 날짜로 나눈다 (DB 시각은 UTC)."""
    return (utcnow() + timedelta(hours=9)).date()


def is_admin():
    names = current_app.config.get("ADMIN_USERNAMES") or set()
    return current_user.is_authenticated and current_user.username in names


def _add(day, **counts):
    """그날 줄이 없으면 만들고, 있으면 숫자만 더한다. SQLite·PostgreSQL 모두 ON CONFLICT 를 지원한다."""
    cols = ["views", "visitors", "new_visitors", "app_opens", "installs", "requests"]
    vals = {c: int(counts.get(c, 0)) for c in cols}
    db.session.execute(text(
        "INSERT INTO daily_stats (day, " + ", ".join(cols) + ") VALUES (:day, "
        + ", ".join(":" + c for c in cols) + ") ON CONFLICT (day) DO UPDATE SET "
        + ", ".join(f"{c} = daily_stats.{c} + excluded.{c}" for c in cols)), {"day": day.isoformat(), **vals})


def _count_visitor(vid, day):
    """처음 온 방문자면 'new', 오늘 처음 다시 온 방문자면 'back', 오늘 이미 센 방문자면 None."""
    d = day.isoformat()
    added = db.session.execute(text(
        "INSERT INTO visitors (vid, first_day, last_day, days, installed) VALUES (:v, :d, :d, 1, :f) "
        "ON CONFLICT (vid) DO NOTHING"), {"v": vid, "d": d, "f": False}).rowcount
    if added:
        return "new"
    back = db.session.execute(text(
        "UPDATE visitors SET last_day = :d, days = days + 1 WHERE vid = :v AND last_day < :d"),
        {"v": vid, "d": d}).rowcount
    return "back" if back else None


def _page_response(response):
    """화면(HTML) 페이지 응답인지. 로봇 요청도 포함해 '페이지 요청 수'로 센다."""
    return (request.method == "GET" and response.status_code == 200 and response.mimetype == "text/html"
            and request.endpoint not in SKIP_ENDPOINTS)


def _human_request():
    # 실제 브라우저는 항상 언어 설정(Accept-Language, 예: ko-KR)을 보낸다. 이름을 숨긴 수집 프로그램은 대부분 보내지 않는다.
    return bool(request.headers.get("Accept-Language", "").strip()) and not BOT_UA.search(request.user_agent.string or "")


@bp.app_template_global()
def count_page():
    """이 화면이 열리면 브라우저가 /stats/hit 신호를 보낼지 (없는 주소·운영자 화면·운영자 브라우저는 보내지 않음)"""
    return bool(request.endpoint) and request.endpoint not in SKIP_ENDPOINTS and not _is_staff()


def _is_staff():
    return request.cookies.get(STAFF_COOKIE) == "1" or is_admin()


def _mark_staff(response):
    if is_admin() and request.cookies.get(STAFF_COOKIE) != "1":
        response.set_cookie(STAFF_COOKIE, "1", max_age=COOKIE_DAYS * 86400, httponly=True, samesite="Lax",
                            secure=current_app.config.get("SESSION_COOKIE_SECURE", False))


# ---------- 유입 경로 ----------
# 이전 사이트 주소(Referer)의 도메인 → 알아보기 쉬운 이름. 위에서부터 먼저 맞는 것을 쓴다 (블로그가 네이버보다 먼저).
KNOWN_SOURCES = [
    ("blog.naver.com", "네이버 블로그"), ("cafe.naver.com", "네이버 카페"), ("search.naver.com", "네이버 검색"),
    ("naver.com", "네이버"), ("search.daum.net", "다음 검색"), ("daum.net", "다음"), ("bing.com", "빙 검색"),
    ("instagram.com", "인스타그램"), ("threads.net", "스레드"), ("threads.com", "스레드"),
    ("youtube.com", "유튜브"), ("youtu.be", "유튜브"), ("facebook.com", "페이스북"),
    ("t.co", "X(트위터)"), ("x.com", "X(트위터)"), ("twitter.com", "X(트위터)"), ("kakao.com", "카카오"),
    ("everytime.kr", "에브리타임"), ("mangomarket.ai.kr", "검은망고"), ("webiz.im", "위비즈"),
    ("disquiet.io", "디스콰이엇"), ("news.hada.io", "GeekNews"), ("velog.io", "벨로그"), ("tistory.com", "티스토리"),
    ("github.com", "GitHub"), ("chatgpt.com", "ChatGPT"), ("chat.openai.com", "ChatGPT"), ("perplexity.ai", "Perplexity"),
]
# 링크 뒤에 붙이는 표시(?from=…) 중 자주 쓸 이름. 없는 이름은 '링크: 이름' 으로 센다.
KNOWN_TAGS = {"webiz": "위비즈", "mango": "검은망고", "mangomarket": "검은망고", "insta": "인스타그램",
              "instagram": "인스타그램", "threads": "스레드", "youtube": "유튜브", "shorts": "유튜브",
              "everytime": "에브리타임", "eta": "에브리타임", "kakao": "카카오", "disquiet": "디스콰이엇",
              "blog": "네이버 블로그", "naverblog": "네이버 블로그", "velog": "벨로그", "github": "GitHub"}
DIRECT = "직접 방문"
TAG_RE = re.compile(r"[^0-9a-z가-힣._-]")


def classify_source(path=None, ref=None):
    """열린 화면(path, 예: /?from=insta)이 어디서 왔는지. 사이트 안에서 옮겨 다닌 것이면 None.
    ① 링크 표시(?from= 또는 ?utm_source=) ② 이전 사이트 주소(ref)의 도메인 ③ 둘 다 없으면 '직접 방문'
    path·ref 를 주지 않으면 이번 요청의 주소와 Referer 를 쓴다."""
    if path is None:
        args, ref = request.args, request.referrer
    else:
        q = parse_qs(urlsplit(path).query)
        args = {k: v[0] for k, v in q.items() if v}
    tag = TAG_RE.sub("", (args.get("from") or args.get("utm_source") or "").strip().lower())[:30]
    if tag:
        return KNOWN_TAGS.get(tag, f"링크: {tag}")
    if not ref:
        return DIRECT
    host = (urlsplit(ref).hostname or "").lower()
    own = {(urlsplit(request.host_url).hostname or "").lower(),
           (urlsplit(current_app.config.get("SITE_URL") or "").hostname or "").lower()}
    if not host or host.removeprefix("www.") in {h.removeprefix("www.") for h in own}:
        return None  # 우리 사이트 안에서 이동 (www.bumu.kr 도 같은 사이트)
    if host.startswith("google.") or ".google." in host:
        return "구글 검색"
    for domain, label in KNOWN_SOURCES:
        if host == domain or host.endswith("." + domain):
            return label
    return host.removeprefix("www.")[:40]


def _count_source(day, path=None, ref=None):
    """같은 브라우저가 같은 경로로 오늘 이미 들어왔으면 세지 않는다 (서명된 세션 쿠키에 오늘 본 경로를 기억)."""
    src = classify_source(path, ref)
    if not src:
        return
    seen = session.get("rm_src") or {}
    today = day.isoformat()
    names = seen.get("s", []) if seen.get("d") == today else []
    if src in names:
        return
    session["rm_src"] = {"d": today, "s": (names + [src])[-20:]}
    db.session.execute(text(
        "INSERT INTO source_stats (day, source, visits) VALUES (:d, :s, 1) "
        "ON CONFLICT (day, source) DO UPDATE SET visits = source_stats.visits + 1"), {"d": today, "s": src})


def _valid_vid(value):
    return bool(value) and len(value) == 32 and all(c in "0123456789abcdef" for c in value)


@bp.after_app_request
def count_request(response):
    """페이지 요청 수(로봇 포함)만 세고, 방문자 번호 쿠키가 없으면 준다. 열람·방문자는 /stats/hit 에서 센다.
    관리자(ADMIN_USERNAMES)와 관리자로 로그인한 적 있는 브라우저는 세지 않는다. 통계가 실패해도 화면은 그대로 보낸다."""
    if request.endpoint == "stats.healthz":  # 서버 깨우기용 주소는 로그인 정보도 읽지 않는다 (DB 조회 0번)
        return response
    _mark_staff(response)
    if not _page_response(response) or _is_staff():
        return response
    try:
        db.session.rollback()  # 화면을 만들며 커밋하지 않은 것이 통계와 함께 저장되지 않게
        _add(today_kst(), requests=1)
        db.session.commit()
    except Exception:  # noqa: BLE001 - 통계 때문에 페이지가 깨지면 안 된다
        db.session.rollback()
        current_app.logger.exception("페이지 요청 통계 저장 실패")
    if not _valid_vid(request.cookies.get(COOKIE)):
        response.set_cookie(COOKIE, secrets.token_hex(16), max_age=COOKIE_DAYS * 86400, httponly=True, samesite="Lax",
                            secure=current_app.config.get("SESSION_COOKIE_SECURE", False))
    return response


@bp.route("/stats/hit", methods=["POST"])
@csrf.exempt  # 숫자만 더하는 신호. 같은 방문자는 하루 한 번만 방문자로 센다
def hit():
    """화면이 브라우저에서 실제로 열렸다는 신호 (app.js 가 보냄). 이때 열람·방문자·유입 경로를 센다.
    쿠키를 저장하지 않는 프로그램은 방문자 번호가 없어 세지 않는다."""
    vid = request.cookies.get(COOKIE)
    if _is_staff() or not _human_request() or not _valid_vid(vid):
        return "", 204
    path = (request.form.get("p") or "/")[:500]
    ref = (request.form.get("r") or "")[:500] or None
    try:
        day = today_kst()
        kind = _count_visitor(vid, day)
        _add(day, views=1, visitors=1 if kind else 0, new_visitors=1 if kind == "new" else 0)
        _count_source(day, path, ref)
        db.session.commit()
        if urlsplit(path).path == "/mix":  # 믹스 화면도 실제로 열렸을 때만 (페이지만 받아 가는 수집기 제외)
            from . import events
            events.track("mix_view")
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("방문 통계 저장 실패")
    return "", 204


# ---------- 서버 깨어 있게 하기 ----------

@bp.route("/healthz")
def healthz():
    """서버가 살아 있는지만 알려 주는 주소. DB 를 전혀 건드리지 않는다.
    Render 상태 검사와 외부 예약 호출(cron)이 이 주소를 쓰면, 웹 서버는 깨어 있어도
    Neon DB 는 사람이 들어올 때만 일해서 무료 사용 시간을 아낀다."""
    resp = make_response("ok", 200)
    resp.mimetype = "text/plain"
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------- 홈 화면에 추가 (PWA) ----------

@bp.route("/app")
def app_start():
    """홈 화면 아이콘으로 열면 여기로 온다 (manifest 의 start_url). 센 뒤 첫 화면으로 보낸다."""
    if not BOT_UA.search(request.user_agent.string or "") and not _is_staff():
        try:
            _add(today_kst(), app_opens=1)
            db.session.commit()
        except Exception:  # noqa: BLE001
            db.session.rollback()
            current_app.logger.exception("앱 실행 통계 저장 실패")
    return redirect(url_for("main.index"))


@bp.route("/stats/installed", methods=["POST"])
@csrf.exempt  # 숫자 하나만 더하는 요청이고, 같은 방문자는 한 번만 센다
def installed():
    if _is_staff():
        return jsonify(ok=True, counted=False)
    vid = request.cookies.get(COOKIE)
    if not _valid_vid(vid):
        return jsonify(ok=False), 400
    try:
        changed = db.session.execute(text(
            "UPDATE visitors SET installed = :t WHERE vid = :v AND installed = :f"),
            {"v": vid, "t": True, "f": False}).rowcount
        if changed:
            _add(today_kst(), installs=1)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("설치 통계 저장 실패")
        return jsonify(ok=False), 500
    return jsonify(ok=True, counted=bool(changed))


@bp.route("/manifest.webmanifest")
def manifest():
    resp = make_response(render_template("pwa/manifest.webmanifest"))
    resp.mimetype = "application/manifest+json"
    return resp


@bp.route("/sw.js")
def service_worker():
    """서비스 워커는 사이트 맨 위 주소에 있어야 모든 페이지를 맡을 수 있다."""
    resp = send_from_directory(current_app.static_folder, "sw.js", mimetype="application/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/offline")
def offline():
    return render_template("pwa/offline.html")


# ---------- 운영자 통계 화면 ----------

def _since_utc(day):
    """한국 날짜 0시 → DB 에 저장된 UTC 시각"""
    return datetime.combine(day, time()) - timedelta(hours=9)


def _filtered(requests, views):
    """로봇·수집기로 보고 뺀 페이지 요청 = 서버가 받은 페이지 요청 - 화면이 실제로 열린 열람.
    요청 수를 세기 전(바꾸기 전) 날은 0. 브라우저 캐시로 연 화면 때문에 열람이 더 많을 수 있어 0 아래로는 내리지 않는다."""
    return max(0, (requests or 0) - (views or 0)) if requests else 0


def _period(start):
    s = db.session.execute(db.select(
        func.coalesce(func.sum(DailyStat.views), 0), func.coalesce(func.sum(DailyStat.visitors), 0),
        func.coalesce(func.sum(DailyStat.new_visitors), 0), func.coalesce(func.sum(DailyStat.app_opens), 0),
        func.coalesce(func.sum(DailyStat.installs), 0), func.coalesce(func.sum(DailyStat.requests), 0),
        func.coalesce(func.sum(DailyStat.views).filter(DailyStat.requests > 0), 0))
        .where(DailyStat.day >= start)).one()
    since = _since_utc(start)
    count = lambda model, *where: db.session.scalar(db.select(func.count()).select_from(model).where(*where))  # noqa: E731
    return {
        "views": s[0], "visitors": s[1], "new_visitors": s[2], "back_visitors": s[1] - s[2],
        "app_opens": s[3], "installs": s[4], "filtered": _filtered(s[5], s[6]),
        "signups": count(User, User.created_at >= since),
        "recipes": count(Recipe, Recipe.created_at >= since, Recipe.origin != "public"),
        "ai_calls": count(AICall, AICall.at >= since),
        "reviews": count(Review, Review.created_at >= since),
        "photo_reviews": count(Review, Review.created_at >= since, Review.has_photo.is_(True)),
    }


# ---------- 날짜별 추이 그래프 · 그날만 보기 ----------
METRICS = {"visitors": ("방문자", "명"), "new_visitors": ("처음 온 사람", "명"), "views": ("페이지 열람", "번"),
           "mixes": ("AI 믹스", "번"), "signups": ("회원가입", "명")}
RANGES = (7, 30, 90)


def _kst_day(dt):
    return (dt + timedelta(hours=9)).date()


def _daily_values(metric, start, end):
    """start~end(한국 날짜) 하루하루의 값. 기록이 없는 날은 0"""
    from .models import MixLog
    values = {}
    if metric in ("visitors", "new_visitors", "views"):
        col = getattr(DailyStat, metric)
        values = dict(db.session.execute(db.select(DailyStat.day, col).where(DailyStat.day >= start, DailyStat.day <= end)).all())
    else:
        model, col = (MixLog, MixLog.created_at) if metric == "mixes" else (User, User.created_at)
        for at in db.session.scalars(db.select(col).where(col >= _since_utc(start), col < _since_utc(end + timedelta(days=1)))):
            d = _kst_day(at)
            values[d] = values.get(d, 0) + 1
    return [(start + timedelta(days=i), int(values.get(start + timedelta(days=i), 0) or 0)) for i in range((end - start).days + 1)]


def _nice_max(v):
    """그래프 위쪽 눈금: 값보다 크거나 같은 1·2·5 단위 (0이면 1)"""
    if v <= 0:
        return 1
    k = 1
    while True:
        for m in (1, 2, 5):
            if m * k >= v:
                return m * k
        k *= 10


def _chart(metric, days, today, selected):
    start = today - timedelta(days=days - 1)
    points = _daily_values(metric, start, today)
    top = _nice_max(max((v for _, v in points), default=0))
    step = 1 if days <= 7 else (5 if days <= 30 else 15)
    n = len(points)
    bars = [{"day": d, "value": v, "pct": round(v * 100 / top, 1), "selected": d == selected,
             "label": (n - 1 - i) % step == 0} for i, (d, v) in enumerate(points)]  # 오늘부터 거꾸로 step 마다 날짜 표시
    label, unit = METRICS[metric]
    return {"metric": metric, "days": days, "label": label, "unit": unit, "bars": bars, "top": top, "half": top / 2,
            "total": sum(v for _, v in points)}


def _day_detail(day):
    """그날 하루만: 방문 숫자, 유입 경로, 이용 흐름, 가입·레시피·후기·AI, 그날 AI 믹스 기록, 그날 활동한 회원"""
    from . import events
    from .models import EventStat, MixLog
    since, until = _since_utc(day), _since_utc(day + timedelta(days=1))
    stat = db.session.get(DailyStat, day)
    count = lambda model, col, *w: db.session.scalar(db.select(func.count()).select_from(model).where(col >= since, col < until, *w))  # noqa: E731
    numbers = {"visitors": stat.visitors if stat else 0, "new_visitors": stat.new_visitors if stat else 0,
               "views": stat.views if stat else 0, "app_opens": stat.app_opens if stat else 0, "installs": stat.installs if stat else 0,
               "requests": stat.requests if stat else 0, "filtered": _filtered(stat.requests, stat.views) if stat else 0,
               "signups": count(User, User.created_at), "recipes": count(Recipe, Recipe.created_at, Recipe.origin != "public"),
               "ai_calls": count(AICall, AICall.at), "reviews": count(Review, Review.created_at)}
    sources = db.session.execute(db.select(SourceStat.source, SourceStat.visits).where(SourceStat.day == day)
                                 .order_by(SourceStat.visits.desc(), SourceStat.source)).all()
    ev = dict(db.session.execute(db.select(EventStat.name, EventStat.count).where(EventStat.day == day)).all())
    flow = [{"label": label, "count": ev.get(name, 0)} for name, label in events.EVENTS.items() if ev.get(name)]
    mixes = db.session.execute(db.select(MixLog, User.nickname).outerjoin(User, User.id == MixLog.user_id)
                               .where(MixLog.created_at >= since, MixLog.created_at < until)
                               .order_by(MixLog.created_at.desc()).limit(100)).all()
    new_users = db.session.scalars(db.select(User).where(User.created_at >= since, User.created_at < until)
                                   .order_by(User.created_at)).all()
    # 그날 무언가를 한 회원: 레시피 등록·후기·AI 믹스 (방문만 한 회원은 누구인지 저장하지 않아서 알 수 없다)
    active = {}
    def add(uid, what):
        if uid:
            active.setdefault(uid, {"recipes": 0, "reviews": 0, "mixes": 0})[what] += 1
    for uid in db.session.scalars(db.select(Recipe.author_id).where(Recipe.created_at >= since, Recipe.created_at < until, Recipe.origin != "public")):
        add(uid, "recipes")
    for uid in db.session.scalars(db.select(Review.user_id).where(Review.created_at >= since, Review.created_at < until)):
        add(uid, "reviews")
    for row, _ in mixes:
        add(row.user_id, "mixes")
    users = {u.id: u for u in db.session.scalars(db.select(User).where(User.id.in_(active)))} if active else {}
    members = sorted(({"user": users[uid], **c} for uid, c in active.items() if uid in users),
                     key=lambda m: -(m["recipes"] + m["reviews"] + m["mixes"]))
    guest_mixes = sum(1 for row, _ in mixes if row.is_guest)
    return {"day": day, "numbers": numbers, "sources": sources, "flow": flow, "mixes": mixes, "new_users": new_users,
            "members": members, "guest_mixes": guest_mixes}


def _parse_day(value, today):
    try:
        d = date.fromisoformat(value or "")
    except ValueError:
        return None
    return d if date(2020, 1, 1) <= d <= today else None


@bp.route("/stats")
def dashboard():
    if not is_admin():
        abort(404)  # 운영자가 아니면 이런 화면이 있다는 것도 알리지 않는다
    today = today_kst()
    metric = request.args.get("metric") if request.args.get("metric") in METRICS else "visitors"
    days = request.args.get("days", type=int) if request.args.get("days", type=int) in RANGES else 30
    day = _parse_day(request.args.get("day"), today)
    chart = _chart(metric, days, today, day)
    common = {"today": today, "chart": chart, "metrics": METRICS, "ranges": RANGES, "day": day, "timedelta_1": timedelta(days=1)}
    if day:
        return render_template("stats.html", detail=_day_detail(day), **common)
    periods = [("오늘", _period(today)), ("최근 7일", _period(today - timedelta(days=6))),
               ("최근 30일", _period(today - timedelta(days=29))), ("전체", _period(date(2000, 1, 1)))]
    rows = db.session.scalars(db.select(DailyStat).where(DailyStat.day >= today - timedelta(days=29))
                              .order_by(DailyStat.day.desc())).all()
    totals = {
        "visitors": db.session.scalar(db.select(func.count()).select_from(Visitor)),
        "returning": db.session.scalar(db.select(func.count()).select_from(Visitor).where(Visitor.days > 1)),
        "installed": db.session.scalar(db.select(func.count()).select_from(Visitor).where(Visitor.installed)),
        "users": db.session.scalar(db.select(func.count()).select_from(User)),
    }
    peak = max((r.visitors for r in rows), default=0)
    from . import events  # 순환 import 를 피해 여기서
    return render_template("stats.html", periods=periods, rows=rows, totals=totals, peak=peak, detail=None,
                           sources=_source_table(today), site=current_app.config.get("SITE_URL") or request.url_root.rstrip("/"),
                           event_rows=events.event_table(today), mix=events.mix_summary(), ai_speed=ai_speed(), **common)


AI_TASK_LABELS = {"mix": "AI 믹스", "adapt": "보유 재료 추천", "import": "붙여넣기 정리", "general": "기타"}


def _pct(sorted_ms, q):
    """정렬된 값에서 q(0~1) 위치의 값 (가까운 순위 방식)"""
    return sorted_ms[min(len(sorted_ms) - 1, int(q * len(sorted_ms)))]


def ai_speed(days=30):
    """최근 days 일 AI 응답 시간: 작업·모델·생각 단계별 횟수, 평균·중간·느린 10% 초, 실패·다시 시도 비율.
    설정(모델·생각 단계)을 바꾸면 줄이 따로 생겨 전후를 비교할 수 있다. 최근에 쓴 설정이 위로 온다."""
    since = utcnow() - timedelta(days=days)
    groups = {}
    for task, model, thinking, ms, ok, retried, at in db.session.execute(
            db.select(AIRun.task, AIRun.model, AIRun.thinking, AIRun.ms, AIRun.ok, AIRun.retried, AIRun.at)
            .where(AIRun.at >= since)):
        g = groups.setdefault((task, model, thinking), {"ok_ms": [], "n": 0, "fail": 0, "retried": 0, "last": at})
        g["n"] += 1
        g["fail"] += 0 if ok else 1
        g["retried"] += 1 if retried else 0
        g["last"] = max(g["last"], at)
        if ok:
            g["ok_ms"].append(ms)
    rows = []
    for (task, model, thinking), g in groups.items():
        ms = sorted(g["ok_ms"])
        sec = lambda v: round(v / 1000, 1)  # noqa: E731
        rows.append({"task": AI_TASK_LABELS.get(task, task), "model": model, "thinking": thinking or "기본값", "n": g["n"],
                     "avg": sec(sum(ms) / len(ms)) if ms else None, "p50": sec(_pct(ms, 0.5)) if ms else None,
                     "p90": sec(_pct(ms, 0.9)) if ms else None, "fail_pct": round(g["fail"] * 100 / g["n"]),
                     "retry_pct": round(g["retried"] * 100 / g["n"]), "last": g["last"]})
    rows.sort(key=lambda r: r["last"], reverse=True)
    return {"days": days, "rows": rows}


def _source_table(today):
    """유입 경로별 오늘·7일·30일·전체 방문 수 (최근 30일이 많은 순, 상위 20개)"""
    def sums(start=None):
        stmt = db.select(SourceStat.source, func.sum(SourceStat.visits)).group_by(SourceStat.source)
        if start:
            stmt = stmt.where(SourceStat.day >= start)
        return dict(db.session.execute(stmt).all())
    d1, d7, d30, all_ = sums(today), sums(today - timedelta(days=6)), sums(today - timedelta(days=29)), sums()
    names = sorted(all_, key=lambda s: (-(d30.get(s) or 0), -(all_.get(s) or 0), s))[:20]
    rows = [{"source": s, "today": d1.get(s, 0), "week": d7.get(s, 0), "month": d30.get(s, 0), "all": all_.get(s, 0)}
            for s in names]
    peak = max((r["month"] for r in rows), default=0)
    return {"rows": rows, "peak": peak}
