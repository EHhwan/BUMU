"""데이터 모델: 사용자, 레시피(재료·조리 순서), 좋아요, 즐겨찾기, AI 레시피 출처, AI 결과 임시 보관."""
import hashlib
import json
from datetime import datetime, timezone

from flask import current_app, has_app_context, url_for
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow():
    """DB 에는 UTC(시간대 정보 없이)로 저장하고, 화면에서 |kst 필터로 한국 시간으로 바꿔 보여 준다."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(20), unique=True, nullable=False, index=True)  # 로그인 아이디 (소문자로 저장)
    nickname = db.Column(db.String(12), unique=True, nullable=False)             # 레시피 작성자로 표시되는 이름
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    is_blocked = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())  # 관리자가 이용 정지한 계정 (로그인 불가)
    # 직접 정한 비밀번호가 있는지. 카카오로 가입한 회원은 False (임의 비밀번호만 있어서 아이디 로그인을 못 함)
    has_password = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    recipes = db.relationship("Recipe", back_populates="author", cascade="all, delete-orphan",
                              order_by="Recipe.created_at.desc()")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)  # 비밀번호 원문은 저장하지 않는다

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def session_token(self):
        """로그인 상태(세션·로그인 유지 쿠키)에 함께 넣는 값. 비밀번호를 바꾸면 달라져서, 다른 기기의 로그인이 풀린다."""
        return hashlib.sha256(self.password_hash.encode()).hexdigest()[:16]

    def get_id(self):
        return f"{self.id}.{self.session_token}"


class Notification(db.Model):
    """사이트 안 알림. 지금은 '내 레시피가 섞였어요'(mixed) 하나: 내 레시피(source_recipe)가 다른 사람의 공개 AI 믹스(recipe)의 원본이 됨."""
    __tablename__ = "notifications"
    __table_args__ = (db.Index("ix_notifications_user_read", "user_id", "read_at"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default="mixed")
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    source_recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    read_at = db.Column(db.DateTime)

    recipe = db.relationship("Recipe", foreign_keys=[recipe_id])
    source_recipe = db.relationship("Recipe", foreign_keys=[source_recipe_id])


class Challenge(db.Model):
    """주간 믹스 챌린지 주제와 기간 (한국 날짜, 시작일·마감일 모두 포함)"""
    __tablename__ = "challenges"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(60), nullable=False)
    description = db.Column(db.String(300), nullable=False, default="")
    starts_on = db.Column(db.Date, nullable=False, index=True)
    ends_on = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    entries = db.relationship("ChallengeEntry", back_populates="challenge", cascade="all, delete-orphan", passive_deletes=True)

    def window(self):
        """기간을 DB 시각(UTC)으로: [시작일 0시, 마감일 다음 날 0시) 한국 시간"""
        from datetime import datetime, time, timedelta
        start = datetime.combine(self.starts_on, time.min) - timedelta(hours=9)
        return start, datetime.combine(self.ends_on + timedelta(days=1), time.min) - timedelta(hours=9)


class ChallengeEntry(db.Model):
    """챌린지 참가작 (회원의 공개 AI 믹스 레시피). 한 레시피는 한 챌린지에 한 번만."""
    __tablename__ = "challenge_entries"
    __table_args__ = (db.UniqueConstraint("challenge_id", "recipe_id", name="uq_challenge_recipe"),)

    id = db.Column(db.Integer, primary_key=True)
    challenge_id = db.Column(db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"), nullable=False, index=True)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    is_winner = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    challenge = db.relationship("Challenge", back_populates="entries")


class SocialAccount(db.Model):
    """소셜 로그인 연결 (지금은 카카오). 카카오 회원번호만 저장하고 닉네임·이메일 같은 정보는 받지 않는다."""
    __tablename__ = "social_accounts"
    __table_args__ = (db.UniqueConstraint("provider", "provider_uid", name="uq_social_uid"),
                      db.UniqueConstraint("user_id", "provider", name="uq_social_user"))

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = db.Column(db.String(20), nullable=False)       # kakao
    provider_uid = db.Column(db.String(64), nullable=False)   # 카카오 회원번호
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User")


# 관리자(ADMIN_USERNAMES)가 올린 AI 레시피는 개인 닉네임 대신 서비스 이름으로 보여 준다 (운영 콘텐츠)
HOUSE_NAME = "버무"


def _is_admin_user(user):
    return bool(user) and has_app_context() and user.username in (current_app.config.get("ADMIN_USERNAMES") or set())


CATEGORIES = ["밥·덮밥·볶음밥", "면", "국·탕·찌개", "반찬", "구이·찜·볶음", "샐러드", "간식·디저트", "기타"]


class Recipe(db.Model):
    __tablename__ = "recipes"

    # 직접 작성 / AI 레시피 믹스 / AI 보유 재료 추천 / 공공 레시피(식품의약품안전처 API 에서 가져옴)
    ORIGINS = ("user", "ai_mix", "ai_pantry", "public")
    AI_ORIGINS = ("ai_mix", "ai_pantry")
    ORIGIN_LABEL = {"user": "직접 작성", "ai_mix": "AI 조합", "ai_pantry": "AI 재료 맞춤", "public": "공공 레시피"}

    id = db.Column(db.Integer, primary_key=True)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(60), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    category = db.Column(db.String(20), nullable=False, default="기타", index=True)
    servings = db.Column(db.Integer, nullable=False)          # 인분
    cook_time_min = db.Column(db.Integer, nullable=False)     # 조리 시간(분)
    origin = db.Column(db.String(20), nullable=False, default="user")
    ai_note = db.Column(db.Text)                              # AI 결과의 '달라진 점·변경 이유' 등 (JSON 문자열, 4차)
    is_public = db.Column(db.Boolean, nullable=False, default=True)  # AI 결과는 비공개로 저장했다가 공개할 수 있다
    external_id = db.Column(db.String(40), unique=True, index=True)  # 공공 레시피의 원본 번호 (같은 레시피 중복 저장 방지)
    extra_info = db.Column(db.Text)                           # 공공 레시피의 출처·영양 정보 (JSON 문자열)
    main_photo_url = db.Column(db.String(500))                # 작성자가 올린 대표 사진 주소 (카드 목록에서 바로 쓰려고 따로 둠)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    author = db.relationship("User", back_populates="recipes")
    ingredients = db.relationship("Ingredient", back_populates="recipe", cascade="all, delete-orphan",
                                  order_by="Ingredient.position", passive_deletes=True)
    steps = db.relationship("Step", back_populates="recipe", cascade="all, delete-orphan",
                            order_by="Step.number", passive_deletes=True)
    likes = db.relationship("Like", back_populates="recipe", cascade="all, delete-orphan", passive_deletes=True)
    photos = db.relationship("RecipePhoto", back_populates="recipe", cascade="all, delete-orphan",
                             order_by="RecipePhoto.step", passive_deletes=True)
    # 이 레시피가 AI 로 만들어졌다면, 재료가 된 원본 레시피들
    sources = db.relationship("RecipeSource", foreign_keys="RecipeSource.recipe_id", back_populates="recipe",
                              cascade="all, delete-orphan", order_by="RecipeSource.position", passive_deletes=True)

    @property
    def is_ai(self):
        return self.origin in self.AI_ORIGINS

    @property
    def main_photo(self):
        return next((p for p in self.photos if p.step == 0), None)

    @property
    def step_photos(self):
        """단계 번호 → 그 단계 사진"""
        return {p.step: p for p in self.photos if p.step > 0}

    @property
    def is_public_data(self):
        """공공 데이터(API)에서 가져온 레시피인가"""
        return self.origin == "public"

    @property
    def public_info(self):
        """공공 레시피의 출처·영양 정보. 다른 레시피는 빈 dict."""
        try:
            return json.loads(self.extra_info) if self.extra_info else {}
        except ValueError:
            return {}

    @property
    def author_label(self):
        """화면에 보여 줄 작성자 이름. 관리자가 올린 AI 레시피는 닉네임 대신 서비스 이름('버무')."""
        if self.is_ai and _is_admin_user(self.author):
            return HOUSE_NAME
        return self.author.nickname

    @property
    def is_house(self):
        return self.author_label == HOUSE_NAME and self.is_ai

    @property
    def public_image(self):
        """공공 레시피의 완성 사진 주소 (없으면 빈 문자열)"""
        return self.public_info.get("image") or ""

    @property
    def step_images(self):
        """조리 순서별 사진 주소 목록: 작성자가 올린 단계 사진 → 공공 레시피 단계 사진 (없는 단계는 빈 문자열)"""
        imgs = self.public_info.get("step_images") or []
        mine = self.step_photos
        return [mine[s.number].src if s.number in mine else (imgs[i] if i < len(imgs) else "")
                for i, s in enumerate(self.steps)]

    @property
    def origin_label(self):
        return self.ORIGIN_LABEL.get(self.origin, "직접 작성")

    @property
    def ai_info(self):
        """AI 결과의 특징·달라진 점·변경 이유 (ai_note JSON). 직접 작성한 레시피는 빈 dict."""
        try:
            return json.loads(self.ai_note) if self.ai_note else {}
        except ValueError:
            return {}


class Ingredient(db.Model):
    __tablename__ = "ingredients"

    id = db.Column(db.Integer, primary_key=True)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False)    # 화면에 보이는 순서
    name = db.Column(db.String(40), nullable=False)
    quantity = db.Column(db.Float)                      # '약간', '적당량' 처럼 수치가 없으면 비워 둔다
    unit = db.Column(db.String(20), nullable=False, default="")  # g, ml, 큰술, 개, 약간 ...

    recipe = db.relationship("Recipe", back_populates="ingredients")


class Step(db.Model):
    __tablename__ = "steps"
    __table_args__ = (db.UniqueConstraint("recipe_id", "number"),)

    id = db.Column(db.Integer, primary_key=True)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    number = db.Column(db.Integer, nullable=False)      # 1, 2, 3 ... 조리 순서
    content = db.Column(db.Text, nullable=False)

    recipe = db.relationship("Recipe", back_populates="steps")


class Like(db.Model):
    """(사용자, 레시피) 조합이 기본키라 같은 사용자는 한 레시피에 좋아요를 한 번만 누를 수 있다."""
    __tablename__ = "likes"

    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    recipe = db.relationship("Recipe", back_populates="likes")


class RecipeSource(db.Model):
    """AI 로 만든 레시피 ↔ 원본 레시피 출처 관계.

    원본이 나중에 삭제돼도 '어떤 레시피에서 왔는지' 표시할 수 있도록 제목·작성자를 함께 기록해 둔다.
    """
    __tablename__ = "recipe_sources"
    __table_args__ = (db.UniqueConstraint("recipe_id", "position"),)

    id = db.Column(db.Integer, primary_key=True)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    source_recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="SET NULL"), index=True)
    position = db.Column(db.Integer, nullable=False)    # 1 = 내 레시피, 2 = 다른 사용자의 레시피
    source_title = db.Column(db.String(60), nullable=False)
    source_author = db.Column(db.String(12), nullable=False)

    recipe = db.relationship("Recipe", foreign_keys=[recipe_id], back_populates="sources")
    source_recipe = db.relationship("Recipe", foreign_keys=[source_recipe_id])

    @property
    def author_label(self):
        """원본 작성자 이름: 원본이 남아 있으면 지금 기준(관리자 AI 레시피는 '버무'), 없으면 저장해 둔 이름"""
        return self.source_recipe.author_label if self.source_recipe else self.source_author


class Bookmark(db.Model):
    """즐겨찾기. 좋아요(공개 인기 지표)와 달리 나만 보는 '다시 만들고 싶은 레시피' 목록."""
    __tablename__ = "bookmarks"

    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class AIDraft(db.Model):
    """저장 전 AI 결과. 사용자가 확인·수정한 뒤 레시피로 저장하면 Recipe 가 만들어진다."""
    __tablename__ = "ai_drafts"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)          # "ai_mix" / "ai_pantry" (= 저장될 레시피의 origin)
    payload = db.Column(db.Text, nullable=False)              # 검증을 통과한 AI 결과 (JSON)
    sources = db.Column(db.Text, nullable=False, default="[]")  # [{id, title, author}, ...] 원본 레시피
    goal = db.Column(db.Text, nullable=False, default="")    # 조합 목표 · 보유 재료 등 요청 내용
    saved_recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    @property
    def data(self):
        return json.loads(self.payload)

    @property
    def source_list(self):
        return json.loads(self.sources or "[]")


class AICall(db.Model):
    """AI 호출 기록 (사용자별 분당 횟수 제한용). 무료 사용량을 한 사람이 다 쓰지 않게 한다."""
    __tablename__ = "ai_calls"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)


class AIRun(db.Model):
    """AI 호출 한 번에 걸린 시간 기록 (/stats 의 'AI 응답 시간'). 어떤 작업·모델·생각 단계에서 몇 초 걸렸는지,
    실패했는지, 다시 시도했는지를 남겨 속도 개선 전후를 숫자로 비교한다. 사용자 정보는 남기지 않는다."""
    __tablename__ = "ai_runs"

    id = db.Column(db.Integer, primary_key=True)
    at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    task = db.Column(db.String(20), nullable=False)       # mix, adapt, import, general
    model = db.Column(db.String(60), nullable=False)
    thinking = db.Column(db.String(20), nullable=False, default="")  # minimal, low, ... ('' = 모델 기본값)
    ms = db.Column(db.Integer, nullable=False)            # 걸린 시간 (밀리초, 다시 시도 포함)
    ok = db.Column(db.Boolean, nullable=False, default=True)
    error = db.Column(db.String(20), nullable=False, default="")    # timeout, busy, quota, other
    retried = db.Column(db.Boolean, nullable=False, default=False)


class PantryItem(db.Model):
    """사용자가 저장해 둔 재료 (집에 늘 있는 기본 양념·자주 쓰는 재료). 보유 재료 추천 때 자동으로 함께 쓴다."""
    __tablename__ = "pantry_items"
    __table_args__ = (db.UniqueConstraint("user_id", "name"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(40), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class DailyStat(db.Model):
    """하루(한국 날짜)마다 모은 방문 통계. 누가 무엇을 봤는지는 남기지 않고 숫자만 더한다."""
    __tablename__ = "daily_stats"

    day = db.Column(db.Date, primary_key=True)
    views = db.Column(db.Integer, nullable=False, default=0)          # 페이지를 연 횟수
    visitors = db.Column(db.Integer, nullable=False, default=0)       # 그날 온 방문자 수 (같은 브라우저는 하루 한 번)
    new_visitors = db.Column(db.Integer, nullable=False, default=0)   # 그중 처음 온 방문자
    app_opens = db.Column(db.Integer, nullable=False, default=0)      # 홈 화면 아이콘으로 연 횟수
    installs = db.Column(db.Integer, nullable=False, default=0)       # 홈 화면에 추가한 횟수
    requests = db.Column(db.Integer, nullable=False, default=0)       # 페이지 요청 (로봇·수집기 포함). 열람(views)과의 차이 = 걸러낸 요청


class Visitor(db.Model):
    """방문자 쿠키(무작위 번호) 하나. 개인 정보 없이 '처음 왔는지 / 다시 왔는지'만 알기 위해 쓴다."""
    __tablename__ = "visitors"

    vid = db.Column(db.String(32), primary_key=True)
    first_day = db.Column(db.Date, nullable=False)
    last_day = db.Column(db.Date, nullable=False)
    days = db.Column(db.Integer, nullable=False, default=1)           # 방문한 날 수
    installed = db.Column(db.Boolean, nullable=False, default=False)  # 홈 화면에 추가했는지 (한 번만 센다)


class Review(db.Model):
    """'만들어 봤어요' 후기: 실제로 만들어 본 사람이 남기는 별점(1~5)·사진·한 줄 후기.
    좋아요(보기에 맛있어 보임)와 달리 실제로 만들어 본 결과라서, 순위는 이 후기를 기준으로 매긴다.
    한 사람은 한 레시피에 후기를 하나만 남기고, 다시 쓰면 고쳐진다."""
    __tablename__ = "reviews"
    __table_args__ = (db.UniqueConstraint("user_id", "recipe_id"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    rating = db.Column(db.Integer, nullable=False)              # 1~5
    comment = db.Column(db.String(300), nullable=False, default="")
    has_photo = db.Column(db.Boolean, nullable=False, default=False)
    photo_url = db.Column(db.String(500))   # 외부 저장소(Supabase Storage)에 올린 사진 주소
    photo_key = db.Column(db.String(200))   # 저장소 안의 이름 (사진을 바꾸거나 지울 때 씀)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    user = db.relationship("User")
    recipe = db.relationship("Recipe")
    photo = db.relationship("ReviewPhoto", uselist=False, cascade="all, delete-orphan", passive_deletes=True)

    @property
    def photo_src(self):
        """화면에 쓸 사진 주소: 외부 저장소 주소, 예전처럼 DB 에 저장한 사진이면 우리 서버 주소, 없으면 None"""
        if self.photo_url:
            return self.photo_url
        if self.has_photo:
            return url_for("recipes.review_photo", review_id=self.id)
        return None


class RecipePhoto(db.Model):
    """작성자가 올린 레시피 사진: 대표 사진(step 0) 1장 + 단계별 사진(step 1~). 단계를 고치거나 순서를 바꾸면
    step 번호를 다시 맞춘다. 배포에서는 외부 저장소(Supabase)에 올리고 주소만, 개발·테스트에서는 DB 에 JPEG 를 저장한다."""
    __tablename__ = "recipe_photos"

    id = db.Column(db.Integer, primary_key=True)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    step = db.Column(db.Integer, nullable=False, default=0)   # 0 = 대표 사진, 1~ = 그 단계
    url = db.Column(db.String(500))                           # 외부 저장소 주소
    key = db.Column(db.String(200))                           # 저장소 안의 이름 (지울 때)
    data = db.deferred(db.Column(db.LargeBinary))             # 저장소가 없을 때 JPEG (목록에서 읽히지 않게 deferred)
    width = db.Column(db.Integer, nullable=False, default=0)
    height = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    recipe = db.relationship("Recipe", back_populates="photos")

    @property
    def src(self):
        # recipes.recipe_photo 주소 (요청 밖·스크립트에서도 쓰도록 직접 만든다)
        return self.url or f"/recipes/photos/{self.id}.jpg"


class ReviewPhoto(db.Model):
    """후기 사진. 서버(Render 무료)는 파일이 재배포 때 지워지므로, 줄인 JPEG 를 DB 에 저장한다.
    목록을 불러올 때 큰 데이터가 같이 읽히지 않도록 후기와 표를 나눴다."""
    __tablename__ = "review_photos"

    review_id = db.Column(db.Integer, db.ForeignKey("reviews.id", ondelete="CASCADE"), primary_key=True)
    data = db.Column(db.LargeBinary, nullable=False)            # JPEG
    width = db.Column(db.Integer, nullable=False)
    height = db.Column(db.Integer, nullable=False)


class GuestDraft(db.Model):
    """로그인하지 않은 사람이 체험으로 만든 AI 믹스 결과. 저장하려고 로그인하면 그 사람의 AIDraft 로 옮겨진다.
    주소에 무작위 token 을 붙여서, 만든 사람만 결과를 다시 열 수 있다."""
    __tablename__ = "guest_drafts"

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(32), nullable=False, unique=True)
    payload = db.Column(db.Text, nullable=False)                 # 검증을 통과한 AI 결과 (JSON)
    sources = db.Column(db.Text, nullable=False, default="[]")
    goal = db.Column(db.Text, nullable=False, default="")
    claimed_draft_id = db.Column(db.Integer, db.ForeignKey("ai_drafts.id", ondelete="SET NULL"))  # 로그인 후 옮겨진 결과
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    kind = "ai_mix"
    saved_recipe_id = None

    @property
    def data(self):
        return json.loads(self.payload)

    @property
    def source_list(self):
        return json.loads(self.sources or "[]")


class GuestAICall(db.Model):
    """로그인하지 않은 체험의 AI 호출 기록 (하루 횟수 제한용). IP 는 원래 값이 아니라 알아볼 수 없게 바꾼 값만 저장한다."""
    __tablename__ = "guest_ai_calls"

    id = db.Column(db.Integer, primary_key=True)
    session_key = db.Column(db.String(32), nullable=False, index=True)
    ip_key = db.Column(db.String(32), nullable=False, index=True)
    at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)


class SourceStat(db.Model):
    """하루(한국 날짜)마다 '어디서 들어왔는지'별 방문 수. 전체 주소는 저장하지 않고 사이트 이름만 남긴다.
    같은 브라우저가 같은 경로로 하루에 여러 번 들어와도 한 번만 센다."""
    __tablename__ = "source_stats"

    day = db.Column(db.Date, primary_key=True)
    source = db.Column(db.String(40), primary_key=True)
    visits = db.Column(db.Integer, nullable=False, default=0)


class MixCache(db.Model):
    """같은 두 레시피·같은 목표·같은 인분으로 이미 만든 AI 믹스 결과. 다시 요청하면 AI 를 부르지 않고 바로 보여 준다.
    원본을 고치면(updated_at 이 바뀌면) 열쇠가 달라져 새로 만든다."""
    __tablename__ = "mix_cache"

    key = db.Column(db.String(64), primary_key=True)
    payload = db.Column(db.Text, nullable=False)
    hits = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)


class Report(db.Model):
    """신고: 레시피·후기가 스팸·욕설·저작권 침해 등일 때 회원이 알린다. 관리 화면에서 처리한다.
    대상이 지워져도 신고 기록은 남긴다 (target_id 는 외래 키가 아님)."""
    __tablename__ = "reports"
    __table_args__ = (db.UniqueConstraint("reporter_id", "target_type", "target_id", name="uq_report_once"),)

    REASONS = {"spam": "스팸·광고", "abuse": "욕설·불쾌한 내용", "copyright": "남의 사진·글 무단 사용",
               "privacy": "개인정보 노출", "danger": "위험하거나 잘못된 조리법", "etc": "기타"}
    TARGETS = ("recipe", "review")

    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), index=True)
    target_type = db.Column(db.String(10), nullable=False)
    target_id = db.Column(db.Integer, nullable=False, index=True)
    reason = db.Column(db.String(20), nullable=False)
    detail = db.Column(db.String(300), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    resolved_at = db.Column(db.DateTime)  # 처리한 시각 (없으면 아직 처리 전)

    reporter = db.relationship("User")

    @property
    def reason_label(self):
        return self.REASONS.get(self.reason, self.reason)


class MixLog(db.Model):
    """AI 믹스 한 번 = 한 줄: 어떤 두 레시피를 어떤 요청으로 섞었고, 예상 궁합은 몇이었는지, 결과를 저장·장보기·평가했는지.
    예상 궁합 보정, 인기 조합 추천, AI 프롬프트 개선에 쓰는 데이터다.
    회원이 탈퇴하면 user_id 만 비워서 누구인지 알 수 없게 남긴다 (개인정보 처리방침에 적음)."""
    __tablename__ = "mix_logs"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), index=True)
    is_guest = db.Column(db.Boolean, nullable=False, default=False)
    recipe_a_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="SET NULL"), index=True)
    recipe_b_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="SET NULL"), index=True)
    title_a = db.Column(db.String(100), nullable=False, default="")
    title_b = db.Column(db.String(100), nullable=False, default="")
    category_a = db.Column(db.String(20), nullable=False, default="")
    category_b = db.Column(db.String(20), nullable=False, default="")
    goal = db.Column(db.String(300), nullable=False, default="")
    servings = db.Column(db.Integer, nullable=False, default=2)
    predicted = db.Column(db.Integer)                    # 그때의 예상 궁합 (%)
    cached = db.Column(db.Boolean, nullable=False, default=False)  # 같은 조합 결과를 다시 씀 (AI 안 부름)
    result_title = db.Column(db.String(100), nullable=False, default="")
    draft_id = db.Column(db.Integer, index=True)         # AIDraft.id (회원)
    guest_draft_id = db.Column(db.Integer, index=True)   # GuestDraft.id (로그인 없이 체험)
    saved_recipe_id = db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="SET NULL"))
    saved_title = db.Column(db.String(100), nullable=False, default="")  # 저장할 때의 이름 (AI 이름을 사용자가 바꿨는지 보는 데이터)
    shopped = db.Column(db.Boolean, nullable=False, default=False)  # 장보기에 담음
    vote = db.Column(db.SmallInteger)                    # 👍 1 / 👎 -1
    voted_at = db.Column(db.DateTime)


class EventStat(db.Model):
    """하루(한국 날짜)마다 행동 수를 센다: 믹스 화면 열기 → 만들기 → 저장·장보기·공유 같은 흐름. 누가 했는지는 남기지 않는다."""
    __tablename__ = "event_stats"

    day = db.Column(db.Date, primary_key=True)
    name = db.Column(db.String(30), primary_key=True)
    count = db.Column(db.Integer, nullable=False, default=0)


class ShoppingItem(db.Model):
    """장보기 목록 한 줄. 체크(샀어요)하면 보유 재료(PantryItem)로 자동으로 옮긴다.
    같은 재료를 여러 레시피에서 담으면 한 줄로 합치고, 어느 레시피 때문인지(sources)와 양(amount)을 이어 붙인다."""
    __tablename__ = "shopping_items"
    __table_args__ = (db.UniqueConstraint("user_id", "key", name="uq_shopping_key"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(40), nullable=False)
    key = db.Column(db.String(40), nullable=False)          # 비교용 이름 (normalize_name)
    amount = db.Column(db.String(60), nullable=False, default="")
    sources = db.Column(db.String(200), nullable=False, default="")  # 필요한 레시피 이름 (' · ' 로 이어 붙임)
    checked = db.Column(db.Boolean, nullable=False, default=False)
    checked_at = db.Column(db.DateTime)
    added_to_pantry = db.Column(db.Boolean, nullable=False, default=False)  # 체크할 때 보유 재료에 새로 넣었는지 (체크 해제 시 되돌림)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
