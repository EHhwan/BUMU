# 🍳 버무 (bumu) — 레시피를 버무리다

**내 레시피와 다른 사람의 레시피를 AI(Gemini)가 조리법이 맞게 합쳐 주고, 가진 재료에 맞게 레시피를 바꿔 주는 레시피 커뮤니티**

> 소프트웨어개발 3회차 과제 **'레시피 믹스'**로 시작해, 과제 이후 이름을 **버무**로 바꾸고 계속 키우고 있습니다. 과제 제출 당시 문서는 `docs/`에 그대로 있습니다.

| | |
|---|---|
| 🌐 **배포 URL** | **https://bumu.kr/** (예전 주소 https://recipe-mix-65dy.onrender.com/ 도 새 주소로 연결됨) |
| 📄 **최종 보고서** | [docs/보고서.md](docs/보고서.md) · [Word 파일](docs/보고서.docx): AI 기능 설명, 검증 기록, 테스트 결과 |
| 👤 **사용 방법** | 회원가입(아이디·닉네임·비밀번호)만 하면 바로 사용할 수 있음. 둘러보기는 로그인 없이 가능 |

| 레시피 둘러보기 | AI 레시피 믹스 | 보유 재료 추천 |
|---|---|---|
| ![첫 화면](docs/report/images/01-home.png) | ![AI 믹스](docs/report/images/04-mix.png) | ![보유 재료](docs/report/images/07-pantry.png) |

## 과제 요구사항

| 요구사항 | 이 프로젝트 | 위치 |
|---|---|---|
| Google Gemini API로 AI 기능 구현 | `google-generativeai` 패키지, `model.generate_content` 사용 | [`app/ai.py`](app/ai.py) 45·56번 줄 |
| 실제 배포 | Render(웹 서버) + Neon(PostgreSQL) | https://bumu.kr/ |
| 전체 코드 | 이 저장소 | |
| AI 기능 설명 | 무엇을 Gemini로 했는지, 왜 AI가 필요했는지 | [보고서 5장](docs/보고서.md#5-ai-기능-설명) |
| 검증 기록 | AI 협업 검증 체크리스트, AI가 만든 초안과 직접 확인·수정한 내용 비교 (16건) | [검증 체크리스트](docs/검증_체크리스트.md) · [보고서 8장](docs/보고서.md#8-검증-기록-ai가-만든-초안-vs-내가-확인수정한-것) |
| 테스트 | 자동 테스트 261개 통과 (SQLite·PostgreSQL) | [`tests/`](tests) |

## 주요 기능

- **AI 레시피 믹스**: 내 레시피 + 다른 사람의 레시피 + 원하는 조합 → 새 레시피와 **원본에서 무엇을 왜 바꿨는지**(추가·제외·분량·순서). 확인하고 고친 뒤 저장, 원본 출처 표시
- **첫 화면**: 맨 위에 할 일 하나(‘두 레시피 섞어 보기’)와 **오늘의 추천 조합**(예상 궁합 70% 이상, 서로 다른 요리 종류 먼저, 날마다 바뀜, 누르면 두 레시피가 골라진 믹스 화면) → 이번 주 인기 레시피 → 인기 믹스 레시피 6개(인기 점수 = 후기 수×3 + 좋아요, 모자라면 최신 AI 믹스). 믹스 카드와 상세에 원본 두 레시피 이름·링크
- **휴대폰 아래 메뉴**: 화면이 좁으면 위 메뉴 대신 아래에 홈·믹스·냉장고·내 레시피
- **예상 궁합**: 두 레시피를 고르면 요리 종류·겹치는 주재료·맛 방향(매운맛↔크림 등)·온도로 계산한 궁합 %를 바로 표시(70% 이상 초록 '잘 어울려요', 45~69% '한번 도전', 45% 미만 '과감한 조합'). AI를 쓰지 않는 일반 코드라 즉시 나옴. 레시피 A와 잘 맞는 **짝꿍 5개** 추천, 레시피 고르는 창에 사진·궁합 % 표시와 궁합순 정렬
- **같은 조합 결과 저장**: 같은 두 레시피·인분·원하는 조합이면 저장해 둔 AI 결과를 바로 보여 줌(30일, 레시피를 고치면 새로 만듦). 이때는 AI 사용 횟수·체험 횟수에 안 셈. AI를 기다리는 동안 '재료 비교 → 양념 조절 → 순서 정리…' 단계 표시
- **로그인 없이 체험**: 처음 온 사람도 공개 레시피 2개로 믹스 결과와 '원본과 비교'까지 볼 수 있음. 브라우저당 하루 3번(같은 IP 하루 10번, 체험 전체 1분 10번). 저장할 때만 로그인·가입하면 방금 결과가 그대로 이어짐
- **보유 재료 추천**: 가진 재료로 만들 수 있는 레시피를 **가진 재료 비율이 높은 순**으로 찾고(일반 코드), 없는 재료는 AI가 **가진 재료로 대신하는 방법**을 제안. 자주 쓰는 재료는 저장해 두고 자동으로 사용
- **만들어 봤어요**: 로그인한 사람이 레시피마다 별점(1~5, 필수)·한 줄 평·완성 사진 1장을 남김(1인 1후기, 수정 가능). 카드에 '만들어 본 사람 N명 · ★4.5'. **인기순**은 후기 수와 평균 별점으로 매기고, 후기가 1~2개뿐이면 보통 점수 쪽으로 당겨 계산(베이즈 평균). 사진은 JPG·PNG·WEBP 5MB까지, 줄이고 위치 정보를 지워 **Supabase Storage**에 저장(설정이 없으면 DB)
- **레시피 커뮤니티**: 회원가입·로그인, 레시피 등록·수정·삭제, 좋아요·즐겨찾기, 띄어쓰기를 무시하는 검색, 최신순·인기순·만들어 본 순·좋아요순, 인분에 따라 재료량 자동 계산
- **검색 노출**: 레시피마다 제목·설명·대표 사진·구조화 데이터(schema.org Recipe, 별점 포함), `sitemap.xml`·`robots.txt`. AI 믹스 레시피는 제목에 원본 두 개 이름이 들어감
- **공공 레시피 1,151개**: 식품의약품안전처 '조리식품의 레시피 DB' API 연결. 재료 글을 이름·양·단위로 나눠 저장하고 영양 정보, 완성 사진(ATT_FILE_NO_MAIN)·단계별 사진(MANUAL_IMG01~20) 표시
- **레시피 사진**: 공공 레시피 완성 사진(식약처) → 사용자가 올린 후기 사진 → AI 믹스는 원본 두 레시피 사진 반반 → 카테고리별 기본 그림 순. 사진마다 출처 표시(식품의약품안전처·만들어 본 사람 사진·원본 레시피 사진·기본 이미지). 늦게 불러오기(lazy), 안 열리면 기본 그림. 공유 미리보기(og:image)는 실제 사진만
- **AI 믹스 카테고리**: 결과 요리 이름으로 정함(예: '…감자 수프' → 국·탕·찌개). 예전 믹스는 관리 화면에서 한 번에 다시 분류
- **홈 화면에 추가**: 휴대폰 홈 화면에 앱처럼 아이콘을 만들어 바로 열 수 있음 (PWA). 인터넷이 끊기면 안내 화면 표시
- **관리자 화면** (`/admin`, `ADMIN_USERNAMES` 계정만): 오늘 가입·레시피·후기·AI 사용(회원/비로그인 체험), 최근 7일 AI 사용, 오늘 AI를 많이 쓴 회원, 공공 레시피·설정 상태 점검. 레시피 공개 전환·삭제, 후기 삭제, 사용자 이용 정지/해제(정지되면 바로 로그아웃·로그인 불가)
- **방문 통계**: 방문자(처음·다시 온 사람), 페이지 열람, 홈 화면 추가·아이콘으로 연 횟수, 가입·레시피·AI 사용을 날짜별로 집계. 운영자만 `/stats`에서 봄. 무작위 번호 쿠키만 쓰고 IP·이름은 저장하지 않음. **유입 경로**(구글·네이버 검색, 네이버 블로그, 인스타그램, 검은망고 등, 링크 뒤 `?from=이름` 표시 우선)도 사이트 이름별 숫자로만 집계

### AI를 쓴 곳과 안 쓴 곳

| Gemini가 하는 일 | 일반 코드가 하는 일 |
|---|---|
| 두 레시피의 재료 합치기, 양념이 과하지 않게 조절, 조리 순서 맞추기, 바꾼 이유 설명, 대체 재료 판단 | 검색·필터, 인기순, 보유 재료 후보 찾기와 순서, 인분별 재료량 계산, 권한 확인, 공공 레시피 변환 |

AI 답은 JSON으로 받아 서버가 형식을 검사하고, 가지지 않은 대체 재료는 코드가 다시 확인해 '사야 해요'로 표시한다. API 키는 서버에서만 쓴다.

## 실행 방법

**Windows:** `start.cmd`를 더블클릭하면 가상환경 → 패키지 설치 → `.env` 확인 → 서버 실행 → 브라우저 열기까지 한 번에 된다.

**직접 실행:**
```
git clone https://github.com/EHhwan/BUMU.git bumu
cd bumu
python -m venv venv
venv\Scripts\activate                 (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env                (Mac/Linux: cp .env.example .env)
python run.py                         → http://127.0.0.1:5000
```

`.env`에 넣는 값 (GitHub에는 올리지 않는다):

| 이름 | 내용 |
|---|---|
| `GEMINI_API_KEY` | Google AI Studio에서 발급한 키 |
| `SECRET_KEY` | 아무 긴 문자열 |
| `FOODSAFETY_API_KEY` | (선택) 식품안전나라 인증키. 있으면 처음 켤 때 공공 레시피를 가져온다 |
| `DATABASE_URL` | (선택) 비워 두면 SQLite 사용 |
| `ADMIN_USERNAMES` | (선택) 방문 통계(`/stats`)를 볼 수 있는 아이디. 사이트에 가입한 내 아이디를 넣는다. 부적절한 후기도 지울 수 있다 |
| `SUPABASE_URL` / `SUPABASE_SERVICE_KEY` / `SUPABASE_BUCKET` | (배포 시 권장) 후기 사진 저장소. Supabase 프로젝트 주소·서버용 비밀 키·공개 버킷 이름(기본 `review-photos`). 비워 두면 사진을 DB에 저장 |
| `CONTACT_EMAIL` | (선택) 사이트 하단 '문의·제휴' 메일. 비워 두면 표시하지 않음 |
| `SITE_URL` | (선택) 사이트 주소. 검색용 대표 주소(canonical)·공유 미리보기·`sitemap.xml`에 쓴다. 비워 두면 접속한 주소 |
| `GOOGLE_SITE_VERIFICATION` / `NAVER_SITE_VERIFICATION` | (선택) 구글 서치 콘솔·네이버 서치어드바이저 사이트 확인 값 (HTML 태그의 content 값) |

- 예시 데이터: `python seed_demo.py` (내 컴퓨터에서 개발할 때만 쓰는 예시 사용자 3명, 레시피 6개)
- 첫 화면용 AI 믹스 만들기: `python seed_mixes.py --author 내아이디` (미리보기) → `--run --public` (어울리는 조합 28개를 앱과 같은 Gemini 믹스로 만들어 공개. 이미 만든 조합은 건너뜀)
- Gemini 연결 확인: `python check_gemini.py`
- 테스트: `python -m pytest tests -q`

## 배포 (Render + Neon)

- 웹 서버는 `render.yaml`로 Render에 만들고, DB는 만료 기간이 없는 Neon 무료 PostgreSQL을 쓴다.
- Render 환경변수에 `GEMINI_API_KEY`, `FOODSAFETY_API_KEY`, `DATABASE_URL`(Neon 주소), `ADMIN_USERNAMES`(내 아이디)를 직접 입력한다. `SECRET_KEY`는 Render가 자동으로 만든다.
- 실행 명령: `gunicorn run:app --workers 1 --threads 4 --timeout 120` (AI 응답이 길면 1분 가까이 걸려서 120초로 늘림)
- `git push` 하면 Render가 자동으로 다시 배포한다.
- 새 도메인을 연결한 뒤 `SITE_URL`을 그 주소로 바꾸면, 예전 `…onrender.com`·`www` 주소로 들어온 요청은 같은 페이지로 301 이동한다 (`/healthz`·폼 제출은 제외).
- 무료 서버는 15분 동안 접속이 없으면 잠든다. 외부 예약 호출(cron-job.org 등)로 `/healthz`를 10분마다 부르면 깨어 있다. `/healthz`는 DB를 건드리지 않아 Neon 무료 사용 시간은 줄지 않는다.

## 폴더 구조

```
run.py                 실행 파일 (python run.py / gunicorn run:app)
app/
  ai.py                Gemini 프롬프트·호출·응답 검사
  mix.py               AI 레시피 믹스, 결과 미리보기·원본과 비교·저장
  pairing.py           예상 궁합 % 계산, 짝꿍 추천 (AI 없이 일반 코드)
  mix_cache.py         같은 조합 AI 결과 저장·재사용
  pantry.py            보유 재료 추천, 저장된 재료, 재료 자동완성
  admin.py             관리자 화면 (대시보드, 레시피·후기 정리, 사용자 정지)
  stats.py             방문 통계, 홈 화면에 추가(manifest·서비스 워커·오프라인 화면)
  seo.py               검색 노출: 레시피 제목·설명·구조화 데이터, robots.txt, sitemap.xml
  photos.py            후기 사진 확인·줄이기·위치 정보 지우기
  storage.py           후기 사진 외부 저장소 (Supabase Storage 업로드·삭제)
  public_recipes.py    공공 레시피 가져오기 (재료 글 → 이름·양·단위)
  main.py              둘러보기 (커뮤니티·공공, 검색·필터·정렬·페이지)
  recipes.py           레시피 등록·수정·삭제·상세, 좋아요, 즐겨찾기
  auth.py              회원가입, 로그인, 로그아웃
  models.py            DB 테이블
  templates/, static/  화면
tests/                 자동 테스트 261개
docs/
  보고서.md / .docx    최종 보고서
  검증_체크리스트.md   AI 협업 검증 체크리스트
  요구사항.md          승인받은 주제와 요구사항
  report/images/       화면 사진
  참고/                상세 테스트 기록, AI 기능 설명 초안 등 개발 과정 자료
  ui-proposal/         처음 만든 화면 시안
```

## 기술

Python · Flask (Flask-Login, Flask-SQLAlchemy, Flask-WTF) · SQLite / PostgreSQL · Bootstrap 5 · Google Gemini API (`gemini-3.6-flash`) · 식품안전나라 OpenAPI · Render · Neon
