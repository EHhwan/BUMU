"""메인(레시피 둘러보기) · 마이페이지"""
import time
from datetime import date

from flask import Blueprint, abort, current_app, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.orm import selectinload

from .extensions import db
from .models import CATEGORIES, Bookmark, Ingredient, Like, Recipe, RecipeSource, Review, User
from .public_recipes import PUBLIC_USERNAME
from . import mix_cache
from .pairing import profile, recommend
from .services import card_context, like_count_column, popular_mixes, popular_this_week, review_order_columns

bp = Blueprint("main", __name__)

PER_PAGE = 12
TIME_FILTERS = {0: "시간 제한 없음", 15: "15분 이하", 30: "30분 이하", 60: "1시간 이하"}
# 둘러보기는 두 칸으로 나눈다: 회원이 올린 레시피(직접 작성 + AI) / 공공 레시피(식품의약품안전처, 1,000개 이상)
# 한 목록에 섞으면 공공 레시피가 페이지 대부분을 차지해 커뮤니티 레시피가 묻히기 때문이다.
SOURCES = {"user": "회원 레시피", "ai": "AI 레시피", "public": "공공 레시피"}
SOURCE_DESC = {"user": "회원이 직접 쓴 레시피", "ai": "두 레시피를 AI로 섞어 만든 레시피", "public": "식품의약품안전처 레시피 DB"}
# 예전 주소: ?source=community (회원+AI 한 칸이던 때) · ?origin=user|ai|public (작성 방식 고르기)
LEGACY_SOURCE = {"community": "user"}
LEGACY_ORIGIN = {"user": "user", "ai": "ai", "public": "public"}
# 정렬: 인기순은 '만들어 봤어요' 후기(수 + 평균 별점, 적은 후기는 보정)로 매긴다. 좋아요(보기에 맛있어 보임)는 따로
SORTS = {"latest": "최신순", "popular": "인기순", "made": "만들어 본 순", "likes": "좋아요순"}
SORT_ALIASES = {"rating": "popular"}  # 예전 주소(?sort=rating)도 인기순으로


def _escape_like(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _no_space(text):
    return "".join(text.split())


def _squeeze(column):
    """DB 쪽 글자에서 공백을 지운 값 (SQLite·PostgreSQL 모두 replace 함수가 있다)"""
    return func.replace(column, " ", "")


def _browse_query(source, q, category, max_time):
    stmt = db.select(Recipe).where(Recipe.is_public.is_(True))
    if source == "public":
        stmt = stmt.where(Recipe.origin == "public")
    elif source == "ai":
        stmt = stmt.where(Recipe.origin.in_(Recipe.AI_ORIGINS))
    else:
        stmt = stmt.where(Recipe.origin == "user")
    if category != "전체":
        stmt = stmt.where(Recipe.category == category)
    if max_time:
        stmt = stmt.where(Recipe.cook_time_min > 0, Recipe.cook_time_min <= max_time)  # 0 = 시간 정보 없음
    if q:
        # 띄어쓰기를 무시하고 비교한다: '새우두부계란찜' 으로도 '새우 두부 계란찜' 을 찾고, 그 반대도 된다
        like = f"%{_escape_like(_no_space(q))}%"
        by_ingredient = db.select(Ingredient.recipe_id).where(_squeeze(Ingredient.name).ilike(like, escape="\\"))
        stmt = stmt.where(or_(_squeeze(Recipe.title).ilike(like, escape="\\"), Recipe.id.in_(by_ingredient)))
    return stmt


COMBO_CANDIDATES = 9  # 추천 조합 후보 수. 첫 화면(3개)과 관리자 '결과 미리 만들기'(6개)가 같은 후보에서 고르게 고정
COMBO_POOL_SECONDS = 600  # 추천 조합 후보(레시피 특징)는 10분마다 새로 읽는다 (테스트에서는 매번)


def _combo_pool():
    """추천 조합 후보: 회원이 직접 쓴 공개 레시피(최신 80개) + 공공 레시피 일부(60개)의 특징.
    첫 화면을 열 때마다 재료까지 읽으면 무거워서, 앱 안에 10분 동안 보관한다. AI 레시피는 이미 섞은 것이라 뺀다."""
    store = current_app.extensions.setdefault("bumu_combo_pool", {})
    if store.get("until", 0) > time.monotonic():
        return store["pool"]
    base = db.select(Recipe).options(selectinload(Recipe.ingredients)).where(Recipe.is_public.is_(True))
    rows = (db.session.scalars(base.where(Recipe.origin == "user").order_by(Recipe.created_at.desc()).limit(80)).all()
            + db.session.scalars(base.where(Recipe.origin == "public").order_by(Recipe.id).limit(60)).all())
    keep = current_app.config.get("COMBO_POOL_SECONDS", 0 if current_app.testing else COMBO_POOL_SECONDS)
    store.update(pool=[profile(r) for r in rows], until=time.monotonic() + keep)
    return store["pool"]


def front_combos(limit=3, personal=True):
    """첫 화면 '오늘의 추천 조합' (예상 궁합이 높은 두 레시피). 로그인했고 내 레시피가 있으면 '내 레시피 + 다른 레시피'로,
    아니면 공개 레시피끼리. AI 결과가 미리 만들어진 조합(ready)을 먼저 보여 준다: 누르면 기다림 없이 바로 결과.
    (AI 사용 안 함. personal=False 면 손님에게 보이는 조합 — 관리자 '결과 미리 만들기'에서 씀)"""
    pool = _combo_pool()
    seed = date.today().toordinal()
    picks = []
    want = max(limit, COMBO_CANDIDATES)  # 후보를 넉넉히 골라 결과가 준비된 조합을 앞으로
    if personal and current_user.is_authenticated:
        own = db.session.scalars(db.select(Recipe).options(selectinload(Recipe.ingredients))
                                 .where(Recipe.author_id == current_user.id, Recipe.origin == "user")
                                 .order_by(Recipe.created_at.desc()).limit(30)).all()
        if own:
            own_ids = {r.id for r in own}
            picks = recommend([profile(r) for r in own], [p for p in pool if p["id"] not in own_ids], want, seed)
    if not picks:
        picks = recommend(pool, pool, want, seed)
    ids = {i for a, b, _ in picks for i in (a, b)}
    me = current_user.id if current_user.is_authenticated else None
    # 보관해 둔 사이에 비공개로 바뀌거나 지워진 레시피는 빼고 보여 준다
    visible = or_(Recipe.is_public.is_(True), Recipe.author_id == me) if me else Recipe.is_public.is_(True)
    by_id = {r.id: r for r in db.session.scalars(db.select(Recipe).where(Recipe.id.in_(ids), visible))} if ids else {}
    combos = [{"a": by_id[a], "b": by_id[b], **res, "ready": mix_cache.ready(by_id[a], by_id[b])}
              for a, b, res in picks if a in by_id and b in by_id]
    combos.sort(key=lambda c: not c["ready"])  # 결과가 있는 조합 먼저 (그 안의 순서는 그대로)
    return combos[:limit]


def _count(stmt):
    return db.session.scalar(db.select(func.count()).select_from(stmt.subquery()))


@bp.route("/")
def index():
    """첫 화면: 추천 조합·이번 주 인기·인기 믹스 + (PC 에서는) 레시피 목록. 검색·필터를 걸면 목록 화면이 된다."""
    return _listing(home=True)


@bp.route("/recipes")
def browse():
    """레시피 둘러보기: 첫 화면의 추천·인기 영역 없이 목록만 (휴대폰 첫 화면이 너무 길어서 목록을 따로 뺐다)"""
    return _listing(home=False)


def _listing(home):
    q = request.args.get("q", "").strip()[:40]
    category = request.args.get("category", "전체")
    if category not in CATEGORIES:
        category = "전체"
    # 둘러보기는 세 칸: 회원 레시피(직접 쓴 것, 처음 보이는 칸) / AI 레시피 / 공공 레시피
    source = request.args.get("source", "user")
    source = LEGACY_SOURCE.get(source, source)
    if request.args.get("origin") in LEGACY_ORIGIN and "source" not in request.args:
        source = LEGACY_ORIGIN[request.args["origin"]]
        home = False  # 예전 '작성 방식' 주소로 오면 첫 화면 꾸밈 없이 그 목록만
    if source not in SOURCES:
        source = "user"
    max_time = request.args.get("time", 0, type=int)
    if max_time not in TIME_FILTERS or source == "public":
        max_time = 0  # 공공 레시피에는 조리 시간 정보가 없다
    sort = request.args.get("sort", "latest")
    sort = SORT_ALIASES.get(sort, sort)
    if sort not in SORTS:
        sort = "latest"

    stmt = _browse_query(source, q, category, max_time)
    # 순위는 모두 일반 코드로 계산한다 (AI 사용 안 함)
    if sort == "made":
        n, score = review_order_columns()
        stmt = stmt.order_by(n.desc(), score.desc(), like_count_column().desc(), Recipe.created_at.desc(), Recipe.id.desc())
    elif sort == "popular":
        # 인기 점수 = 베이즈 평균: (별점 합 + 3 × 3.5) / (후기 수 + 3). 후기가 1~2개뿐이면 보통 점수(3.5) 쪽으로
        # 당겨지므로, 별 5점 하나짜리가 4.6점 20개짜리보다 위로 가지 않는다. 후기가 있는 레시피가 먼저.
        n, score = review_order_columns()
        stmt = stmt.order_by((n > 0).desc(), score.desc(), n.desc(), like_count_column().desc(),
                             Recipe.created_at.desc(), Recipe.id.desc())
    elif sort == "likes":
        stmt = stmt.order_by(like_count_column().desc(), Recipe.created_at.desc(), Recipe.id.desc())
    elif source == "public":
        stmt = stmt.order_by(Recipe.id)  # 공공 레시피는 한꺼번에 들어와 등록 시각이 같으므로 원본 순서대로
    else:
        stmt = stmt.order_by(Recipe.created_at.desc(), Recipe.id.desc())

    page_no = max(1, request.args.get("page", 1, type=int) or 1)
    page = db.paginate(stmt, page=page_no, per_page=PER_PAGE, error_out=False)
    if page.pages and page_no > page.pages:  # 없는 페이지 번호를 넣으면 마지막 페이지로
        page = db.paginate(stmt, page=page.pages, per_page=PER_PAGE, error_out=False)
    # 칸 이름 옆에 보여 줄 개수 (검색어·요리 종류는 세 칸에 똑같이 적용)
    totals = {key: _count(_browse_query(key, q, category, 0)) for key in SOURCES}
    filters = {"q": q, "category": category, "time": max_time, "sort": sort, "source": source}
    filtered = bool(q or category != "전체" or max_time)
    # 첫 화면(검색·필터 없이 처음 연 화면)에는 '이번 주 인기 레시피'를 맨 위에 보여 준다
    front = home and not filtered and page.page == 1 and source == "user" and sort == "latest"
    top = popular_this_week(8) if front else []  # 가로로 넘기는 목록이라 8개
    # 첫 화면의 '인기 믹스 레시피' (검색·필터 없이 커뮤니티 칸 첫 페이지일 때만)
    landing = home and not filtered and page.page == 1 and source == "user"
    mixes = popular_mixes(9) if landing else []
    combos = front_combos() if landing else []
    return render_template("index.html", page=page, recipes=page.items, filters=filters, sources=SOURCES, totals=totals,
                           categories=CATEGORIES, time_filters=TIME_FILTERS, sorts=SORTS, source_desc=SOURCE_DESC,
                           filtered=filtered, front=front, top=top, mixes=mixes, combos=combos, landing=landing,
                           **card_context(list(page.items) + list(top) + list(mixes)))


@bp.route("/cooks/<int:user_id>")
def cook(user_id):
    """작성자 페이지: 그 사람이 공개한 레시피(직접 작성 / AI 믹스)와 받은 반응.
    운영자가 만든 AI 레시피는 '버무' 이름으로 나가므로 여기에 넣지 않는다 (운영자 계정이 드러나지 않게)."""
    user = db.session.get(User, user_id)
    if user is None or user.is_blocked or user.username == PUBLIC_USERNAME:
        abort(404)
    tab = request.args.get("tab", "user")
    if tab not in ("user", "ai"):
        tab = "user"
    shown_all = db.session.scalars(db.select(Recipe).where(Recipe.author_id == user.id, Recipe.is_public.is_(True))
                                   .order_by(Recipe.created_at.desc())).all()
    shown_all = [r for r in shown_all if not r.is_house]
    own = [r for r in shown_all if not r.is_ai]
    ai_made = [r for r in shown_all if r.is_ai]
    ids = [r.id for r in shown_all]
    from .services import not_self_review
    reviews_got = db.session.scalar(db.select(func.count(Review.id)).where(Review.recipe_id.in_(ids), not_self_review())) if ids else 0
    likes_got = db.session.scalar(db.select(func.count(Like.user_id)).where(Like.recipe_id.in_(ids))) if ids else 0
    mixed_by_others = db.session.scalar(
        db.select(func.count(func.distinct(RecipeSource.recipe_id))).join(Recipe, Recipe.id == RecipeSource.recipe_id)
        .where(RecipeSource.source_recipe_id.in_(ids), Recipe.is_public.is_(True), Recipe.author_id != user.id)) if ids else 0
    shown = {"user": own, "ai": ai_made}[tab]
    is_me = current_user.is_authenticated and current_user.id == user.id
    return render_template("cook.html", cook=user, tab=tab, shown=shown, is_me=is_me,
                           counts={"user": len(own), "ai": len(ai_made)},
                           got={"reviews": reviews_got, "likes": likes_got, "mixed": mixed_by_others},
                           **card_context(shown))


@bp.route("/me")
@login_required
def mypage():
    tab = request.args.get("tab", "user")
    if tab not in ("user", "ai", "favorites"):
        tab = "user"
    mine = [r for r in current_user.recipes if not r.is_ai]
    ai_made = [r for r in current_user.recipes if r.is_ai]
    favorites = db.session.scalars(
        db.select(Recipe).join(Bookmark, Bookmark.recipe_id == Recipe.id)
        .where(Bookmark.user_id == current_user.id, or_(Recipe.is_public.is_(True), Recipe.author_id == current_user.id))
        .order_by(Bookmark.created_at.desc())
    ).all()
    shown = {"user": mine, "ai": ai_made, "favorites": favorites}[tab]
    return render_template("mypage.html", tab=tab, shown=shown, counts={"user": len(mine), "ai": len(ai_made), "favorites": len(favorites)},
                           **card_context(shown))
