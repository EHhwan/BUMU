# 🍳 레시피 믹스 (Recipe Mix)

**내 레시피와 다른 사람의 레시피를 AI(Gemini)가 조리법이 맞게 합쳐 주고, 가진 재료에 맞게 레시피를 바꿔 주는 레시피 커뮤니티**

소프트웨어개발 3회차 (AI 기능이 들어간 웹서비스) · 경동대학교 소프트웨어학과 2221022 김태환 · 개인 개발 (2026.10.20 ~ 11.29)

| | |
|---|---|
| 🌐 **배포 URL** | **https://recipe-mix-65dy.onrender.com/** (첫 접속은 30~60초 걸릴 수 있음) |
| 📄 **최종 보고서** | [docs/보고서.md](docs/보고서.md) · [Word 파일](docs/보고서.docx): AI 기능 설명, 검증 기록, 테스트 결과 |
| 👤 **체험용 계정** | jieun / minsu / soyeon (비밀번호 `demo1234`), 직접 회원가입도 가능 |

| 레시피 둘러보기 | AI 레시피 믹스 | 보유 재료 추천 |
|---|---|---|
| ![첫 화면](docs/report/images/01-home.png) | ![AI 믹스](docs/report/images/04-mix.png) | ![보유 재료](docs/report/images/07-pantry.png) |

## 과제 요구사항

| 요구사항 | 이 프로젝트 | 위치 |
|---|---|---|
| Google Gemini API로 AI 기능 구현 | `google-generativeai` 패키지, `model.generate_content` 사용 | [`app/ai.py`](app/ai.py) 45·56번 줄 |
| 실제 배포 | Render(웹 서버) + Neon(PostgreSQL) | https://recipe-mix-65dy.onrender.com/ |
| 전체 코드 | 이 저장소 | |
| AI 기능 설명 | 무엇을 Gemini로 했는지, 왜 AI가 필요했는지 | [보고서 5장](docs/보고서.md#5-ai-기능-설명) |
| 검증 기록 | AI 협업 검증 체크리스트, AI가 만든 초안과 직접 확인·수정한 내용 비교 (16건) | [검증 체크리스트](docs/검증_체크리스트.md) · [보고서 8장](docs/보고서.md#8-검증-기록-ai가-만든-초안-vs-내가-확인수정한-것) |
| 테스트 | 자동 테스트 117개 통과 (SQLite·PostgreSQL) | [`tests/`](tests) |

## 주요 기능

- **AI 레시피 믹스**: 내 레시피 + 다른 사람의 레시피 + 원하는 조합 → 새 레시피와 **원본에서 무엇을 왜 바꿨는지**(추가·제외·분량·순서). 확인하고 고친 뒤 저장, 원본 출처 표시
- **보유 재료 추천**: 가진 재료로 만들 수 있는 레시피를 **가진 재료 비율이 높은 순**으로 찾고(일반 코드), 없는 재료는 AI가 **가진 재료로 대신하는 방법**을 제안. 자주 쓰는 재료는 저장해 두고 자동으로 사용
- **레시피 커뮤니티**: 회원가입·로그인, 레시피 등록·수정·삭제, 좋아요·즐겨찾기, 띄어쓰기를 무시하는 검색, 최신순·인기순, 인분에 따라 재료량 자동 계산
- **공공 레시피 1,151개**: 식품의약품안전처 '조리식품의 레시피 DB' API 연결. 재료 글을 이름·양·단위로 나눠 저장하고 영양 정보 표시

### AI를 쓴 곳과 안 쓴 곳

| Gemini가 하는 일 | 일반 코드가 하는 일 |
|---|---|
| 두 레시피의 재료 합치기, 양념이 과하지 않게 조절, 조리 순서 맞추기, 바꾼 이유 설명, 대체 재료 판단 | 검색·필터, 인기순, 보유 재료 후보 찾기와 순서, 인분별 재료량 계산, 권한 확인, 공공 레시피 변환 |

AI 답은 JSON으로 받아 서버가 형식을 검사하고, 가지지 않은 대체 재료는 코드가 다시 확인해 '사야 해요'로 표시한다. API 키는 서버에서만 쓴다.

## 실행 방법

**Windows:** `start.cmd`를 더블클릭하면 가상환경 → 패키지 설치 → `.env` 확인 → 서버 실행 → 브라우저 열기까지 한 번에 된다.

**직접 실행:**
```
git clone https://github.com/EHhwan/software.git recipe-mix
cd recipe-mix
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

- 예시 데이터: `python seed_demo.py` (예시 사용자 3명, 레시피 6개)
- Gemini 연결 확인: `python check_gemini.py`
- 테스트: `python -m pytest tests -q`

## 배포 (Render + Neon)

- 웹 서버는 `render.yaml`로 Render에 만들고, DB는 만료 기간이 없는 Neon 무료 PostgreSQL을 쓴다.
- Render 환경변수에 `GEMINI_API_KEY`, `FOODSAFETY_API_KEY`, `DATABASE_URL`(Neon 주소)을 직접 입력한다. `SECRET_KEY`는 Render가 자동으로 만든다.
- 실행 명령: `gunicorn run:app --workers 1 --threads 4 --timeout 120` (AI 응답이 길면 1분 가까이 걸려서 120초로 늘림)
- `git push` 하면 Render가 자동으로 다시 배포한다.

## 폴더 구조

```
run.py                 실행 파일 (python run.py / gunicorn run:app)
app/
  ai.py                Gemini 프롬프트·호출·응답 검사
  mix.py               AI 레시피 믹스, 결과 미리보기·원본과 비교·저장
  pantry.py            보유 재료 추천, 저장된 재료, 재료 자동완성
  public_recipes.py    공공 레시피 가져오기 (재료 글 → 이름·양·단위)
  main.py              둘러보기 (커뮤니티·공공, 검색·필터·정렬·페이지)
  recipes.py           레시피 등록·수정·삭제·상세, 좋아요, 즐겨찾기
  auth.py              회원가입, 로그인, 로그아웃
  models.py            DB 테이블
  templates/, static/  화면
tests/                 자동 테스트 117개
docs/
  보고서.md / .docx    최종 보고서
  검증_체크리스트.md   AI 협업 검증 체크리스트
  시연_시나리오.md     데모데이 시연 순서
  요구사항.md          승인받은 주제와 요구사항
  report/images/       화면 사진
  참고/                상세 테스트 기록, AI 기능 설명 초안 등 개발 과정 자료
  ui-proposal/         처음 만든 화면 시안
```

## 기술

Python · Flask (Flask-Login, Flask-SQLAlchemy, Flask-WTF) · SQLite / PostgreSQL · Bootstrap 5 · Google Gemini API (`gemini-3.6-flash`) · 식품안전나라 OpenAPI · Render · Neon
