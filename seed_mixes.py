"""첫 화면 '인기 믹스 레시피'를 채울 AI 믹스 레시피 만들기 (앱과 똑같은 Gemini 믹스 기능을 그대로 쓴다).

  python seed_mixes.py --author 내아이디               # 미리보기: 어떤 조합을 만들지 목록만 (AI 호출 없음)
  python seed_mixes.py --author 내아이디 --run          # 실제로 만들기 (나만 보기로 저장)
  python seed_mixes.py --author 내아이디 --run --public # 만들면서 바로 커뮤니티에 공개

- .env 의 GEMINI_API_KEY 와 DATABASE_URL(Neon 주소)을 쓴다. 배포 DB 에 넣으려면 Render 와 같은 DATABASE_URL 이 필요하다.
- 레시피 이름으로 원본을 찾고(띄어쓰기 무시), 없는 조합은 건너뛴다. 이미 만든 조합도 건너뛰어 여러 번 실행해도 된다.
- 무료 사용량을 지키려고 한 번 만들 때마다 --delay 초 쉰다. 사용량 한도(429)에 걸리면 멈춘다.
- 후기·좋아요는 만들지 않는다. 실제로 만들어 보고 '만들어 봤어요'로 남겨 주세요."""
import argparse
import json
import sys
import time

from sqlalchemy import func

# (레시피 A 후보 이름들, 레시피 B 후보 이름들, 조합 목표). 후보는 앞에서부터 찾아서 처음 찾은 것을 쓴다.
PAIRS = [
    (["김치볶음밥"], ["버섯 크림 리소토"], "김치의 산미는 살리고 크림으로 부드럽게, 한 그릇 요리로 만들어 주세요."),
    (["김치볶음밥"], ["대파 달걀 덮밥"], "대파 향과 부드러운 달걀을 더한 김치볶음밥으로 만들어 주세요."),
    (["토마토 달걀볶음"], ["대파 달걀 덮밥"], "토마토의 새콤함이 살아 있는 달걀 덮밥 한 그릇으로 만들어 주세요."),
    (["감자 양파 수프"], ["버섯 크림 리소토"], "감자와 버섯이 함께 들어간 부드러운 크림 요리로 만들어 주세요."),
    (["버섯구이와 두부타르타르", "버섯구이"], ["대파 달걀 덮밥"], "버섯과 두부를 올린 든든한 덮밥으로 만들어 주세요."),
    (["새우 두부 계란찜", "계란찜"], ["대파 달걀 덮밥"], "부드러운 계란찜을 밥 위에 올린 덮밥으로 만들어 주세요."),
    (["토마토 가지 카프레제", "카프레제"], ["토마토 달걀볶음"], "토마토와 가지를 살린 따뜻한 볶음 요리로 만들어 주세요."),
    (["고추장 라따뚜이", "라따뚜이"], ["버섯 크림 리소토"], "고추장 채소의 매콤함을 크림 리소토와 어울리게 만들어 주세요."),
    (["표고버섯 청경채국", "청경채국"], ["된장국"], "표고버섯 향이 나는 순한 된장국으로 만들어 주세요."),
    (["된장 두부찌개", "두부찌개"], ["부대된장찌개", "부대찌개"], "두 찌개의 장점을 살리되 너무 짜지 않게 만들어 주세요."),
    (["구운채소와 간장레몬", "구운채소"], ["들기름 비빔국수"], "구운 채소를 올린 상큼한 비빔국수로 만들어 주세요."),
    (["양배추감자전", "감자전"], ["토마토 달걀볶음"], "아이도 잘 먹는 부드러운 전 요리로 만들어 주세요."),
    (["닭가슴살 브로콜리 만두", "만두"], ["감자 양파 수프"], "만두를 넣은 든든한 수프 한 그릇으로 만들어 주세요."),
    (["파프리카 물김치", "물김치"], ["들기름 비빔국수"], "시원한 물김치 국물에 말아 먹는 국수로 만들어 주세요."),
    (["순두부 사과 소스 오이무침", "오이무침"], ["들기름 비빔국수"], "새콤달콤한 오이를 곁들인 고소한 비빔국수로 만들어 주세요."),
    (["시금치 우유 소스", "시금치"], ["감자 양파 수프"], "시금치를 넣은 초록빛 감자 수프로 만들어 주세요."),
    (["우렁된장소스 배추롤", "배추롤"], ["김치볶음밥"], "배추에 김치볶음밥을 싸 먹는 한입 요리로 만들어 주세요."),
    (["불고기"], ["대파 달걀 덮밥"], "불고기와 달걀을 함께 올린 한 그릇 덮밥으로 만들어 주세요."),
    (["잡채"], ["들기름 비빔국수"], "잡채 채소를 넣은 고소한 비빔국수로 만들어 주세요."),
    (["떡볶이"], ["버섯 크림 리소토"], "맵지 않은 크림 떡볶이로 만들어 주세요."),
    (["계란말이"], ["김치볶음밥"], "김치볶음밥을 계란으로 말아 도시락에 넣기 좋게 만들어 주세요."),
    (["콩나물"], ["김치볶음밥"], "아삭한 콩나물을 넣은 김치 콩나물밥으로 만들어 주세요."),
    (["미역국"], ["된장국"], "미역과 된장이 어울리는 순한 국으로 만들어 주세요."),
    (["카레"], ["감자 양파 수프"], "감자와 양파를 듬뿍 넣은 부드러운 카레 수프로 만들어 주세요."),
    (["두부조림", "두부"], ["토마토 달걀볶음"], "두부와 토마토로 만드는 단백질 반찬으로 만들어 주세요."),
    (["비빔밥"], ["들기름 비빔국수"], "비빔밥 나물을 올린 들기름 비빔국수로 만들어 주세요."),
    (["닭가슴살 샐러드", "닭가슴살"], ["토마토 가지 카프레제", "카프레제"], "가볍게 먹는 한 끼 샐러드로 만들어 주세요."),
    (["버섯"], ["김치볶음밥"], "버섯을 듬뿍 넣어 식감이 좋은 김치볶음밥으로 만들어 주세요."),
]


def _squeeze(text):
    return "".join(text.split())


def find_recipe(db, Recipe, names):
    """후보 이름 중 처음으로 찾은 공개 레시피. 커뮤니티 레시피 → 공공 레시피, 이름이 짧은(더 일치하는) 것부터."""
    for name in names:
        key = f"%{_squeeze(name)}%"
        r = db.session.scalars(
            db.select(Recipe).where(Recipe.is_public.is_(True), Recipe.origin != "ai_mix", Recipe.origin != "ai_pantry",
                                    func.replace(Recipe.title, " ", "").like(key))
            .order_by((Recipe.origin == "public").asc(), func.length(Recipe.title), Recipe.id)).first()
        if r:
            return r
    return None


def already_mixed(db, RecipeSource, a, b):
    pairs = db.session.execute(db.select(RecipeSource.recipe_id, RecipeSource.source_recipe_id)
                               .where(RecipeSource.source_recipe_id.in_([a.id, b.id]))).all()
    by_recipe = {}
    for rid, sid in pairs:
        by_recipe.setdefault(rid, set()).add(sid)
    return any(s == {a.id, b.id} for s in by_recipe.values())


def seed(app, author_name, run=False, public=False, count=30, delay=8.0, out=print):
    from app import ai
    from app.extensions import db
    from app.models import AIDraft, Recipe, RecipeSource, User
    from app.services import save_draft_as_recipe, source_info

    made = []
    with app.app_context():
        author = db.session.scalar(db.select(User).where(User.username == author_name.lower()))
        if author is None:
            out(f"아이디 '{author_name}' 를 찾지 못했어요. 사이트에 가입한 아이디를 넣어 주세요.")
            return None
        plan, missing, planned = [], [], set()
        for a_names, b_names, goal in PAIRS:
            a, b = find_recipe(db, Recipe, a_names), find_recipe(db, Recipe, b_names)
            if not a or not b or a.id == b.id:
                missing.append(f"{a_names[0]} + {b_names[0]}")
                continue
            if frozenset((a.id, b.id)) in planned:  # 넓은 후보 이름('버섯' 등)으로 같은 조합이 또 잡힌 경우
                continue
            planned.add(frozenset((a.id, b.id)))
            if already_mixed(db, RecipeSource, a, b):
                out(f"  건너뜀(이미 있음): {a.title} + {b.title}")
                continue
            plan.append((a, b, goal))
        plan = plan[:count]
        out(f"만들 조합 {len(plan)}개" + ("" if run else " (미리보기: --run 을 붙이면 실제로 만들어요)"))
        for i, (a, b, goal) in enumerate(plan, 1):
            out(f"  {i:2}. {a.title}  +  {b.title}   ← {goal}")
        if missing:
            out(f"원본을 찾지 못해 건너뛴 조합 {len(missing)}개: " + ", ".join(missing))
        if not run:
            return []

        for i, (a, b, goal) in enumerate(plan, 1):
            try:
                result = ai.mix_recipes(a, b, goal, 2)
            except ai.AIUnavailable as e:
                out(f"  {i:2}. 실패: {a.title} + {b.title} ({e})")
                if any(k in str(e).lower() for k in ("429", "quota", "exhausted", "rate limit")):
                    out("AI 사용량 한도에 걸려서 멈춰요. 잠시 뒤(또는 내일) 다시 실행하면 남은 조합부터 이어서 만들어요.")
                    break
                continue
            draft = AIDraft(user_id=author.id, kind="ai_mix", payload=json.dumps(result, ensure_ascii=False),
                            sources=json.dumps([source_info(a), source_info(b)], ensure_ascii=False), goal=goal)
            db.session.add(draft)
            db.session.flush()
            recipe = save_draft_as_recipe(draft)
            if public:
                recipe.is_public = True
                db.session.commit()
            made.append(recipe.id)
            out(f"  {i:2}. 완료: {recipe.title}  ({a.title} + {b.title}){' · 공개' if public else ' · 나만 보기'}")
            if i < len(plan) and delay:
                time.sleep(delay)
        out(f"\n{len(made)}개를 만들었어요." + ("" if public else " 마이페이지 → AI로 만든 레시피에서 확인하고 공개해 주세요."))
    return made


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="첫 화면용 AI 믹스 레시피 만들기")
    p.add_argument("--author", required=True, help="레시피를 올릴 사이트 아이디 (관리자 아이디 추천)")
    p.add_argument("--run", action="store_true", help="실제로 AI 를 불러 만든다 (없으면 미리보기)")
    p.add_argument("--public", action="store_true", help="만들면서 바로 커뮤니티에 공개")
    p.add_argument("--count", type=int, default=30, help="최대 몇 개 만들지 (기본 30)")
    p.add_argument("--delay", type=float, default=8.0, help="한 번 만들고 쉬는 초 (기본 8초, 무료 사용량 보호)")
    args = p.parse_args()
    from app import create_app
    result = seed(create_app(), args.author, run=args.run, public=args.public, count=args.count, delay=args.delay)
    sys.exit(1 if result is None else 0)
