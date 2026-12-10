"""환경변수로 바뀌는 설정. 비밀 값(API 키, SECRET_KEY, DB 주소)은 코드에 적지 않고 .env 나 배포 플랫폼에 둔다."""
import os
from datetime import timedelta


def database_url(instance_path):
    """DATABASE_URL 이 있으면 그 DB(배포용 PostgreSQL), 없으면 instance 폴더의 SQLite(개발용)."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        return "sqlite:///" + os.path.join(instance_path, "recipe_mix.db")
    # Render 등은 postgres:// 로 주는데 SQLAlchemy 는 postgres:// 를 인식하지 못하고,
    # SQLAlchemy 2.1 부터는 드라이버를 안 적으면 psycopg(3) 를 찾으므로 설치한 psycopg2 를 직접 지정한다
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg2://" + url[len(prefix):]
    return url


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-change-me")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}  # 오래 쉰 DB 연결이 끊겨 있어도 다시 연결

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_DURATION = timedelta(days=14)  # '로그인 유지' 를 체크했을 때
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"

    # 한 번에 올리는 크기 제한. 레시피는 대표 사진 + 단계별 사진을 함께 올린다 (화면에서 사진을 줄여서 보내므로 보통 장당 0.5MB 안팎).
    # 사진 한 장은 photos.MAX_UPLOAD_MB(5MB)까지. 넘으면 413 → 안내 문구
    MAX_CONTENT_LENGTH = 30 * 1024 * 1024
    # 후기 사진 저장소 (Supabase Storage 공개 버킷). 비워 두면 사진을 DB 에 저장한다 (개발·테스트용).
    # SUPABASE_SERVICE_KEY 는 서버 전용 비밀 키라 Render 환경변수에만 넣는다.
    SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
    SUPABASE_BUCKET = os.environ.get("SUPABASE_BUCKET", "review-photos").strip() or "review-photos"
    # 사이트 주소 (예: https://recipe-mix-65dy.onrender.com). 검색용 대표 주소·공유 미리보기·사이트 지도에 쓴다.
    # 코드에 적지 않고 환경변수로 받으며, 비워 두면 요청이 들어온 주소를 그대로 쓴다.
    SITE_URL = os.environ.get("SITE_URL", "").strip().rstrip("/")
    # 구글 서치 콘솔·네이버 서치어드바이저 사이트 소유 확인 값 (HTML 태그 방식의 content 값만)
    GOOGLE_SITE_VERIFICATION = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()
    NAVER_SITE_VERIFICATION = os.environ.get("NAVER_SITE_VERIFICATION", "").strip()
    # 사이트 하단에 보여 줄 문의 메일 (서비스 전용 메일). 비워 두면 문의 줄을 보여 주지 않는다
    CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "").strip()
    # 개인정보 처리방침의 '개인정보 보호책임자' 이름 (실명). 공개 저장소에 남지 않게 코드가 아니라 환경변수로 넣는다
    PRIVACY_OFFICER = os.environ.get("PRIVACY_OFFICER", "").strip()
    # 카카오톡 공유용 JavaScript 키 (developers.kakao.com → 앱 키). 웹에 공개되는 키이고, 등록한 도메인에서만 동작한다
    KAKAO_JS_KEY = os.environ.get("KAKAO_JS_KEY", "").strip()
    # 카카오 로그인: 같은 카카오 앱의 REST API 키 (없으면 카카오 로그인 버튼을 숨긴다). Client Secret 은 켠 경우만
    KAKAO_REST_KEY = os.environ.get("KAKAO_REST_KEY", "").strip()
    # 주간 믹스 챌린지 공개 여부. 당첨 보상을 정하기 전까지는 꺼 둔다 (일반 사용자에게 '준비 중', 운영자는 미리 보기)
    CHALLENGE_OPEN = os.environ.get("CHALLENGE_OPEN", "").strip().lower() in ("1", "true", "yes", "on")
    KAKAO_CLIENT_SECRET = os.environ.get("KAKAO_CLIENT_SECRET", "").strip()

    # 방문 통계(/stats)를 볼 수 있는 아이디. 쉼표로 여러 개 (예: ADMIN_USERNAMES=myid)
    ADMIN_USERNAMES = {n.strip().lower() for n in os.environ.get("ADMIN_USERNAMES", "").split(",") if n.strip()}

    WTF_CSRF_TIME_LIMIT = None  # 폼을 오래 띄워 둬도(레시피 작성 중) 토큰이 만료되지 않게
