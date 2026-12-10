"""예상 궁합: 두 레시피가 섞었을 때 잘 어울릴지 0~100 점으로 어림한다 (AI 를 쓰지 않는 규칙 계산, 바로 나옴).

맛을 보장하는 숫자가 아니라 '고를 때 참고하는 예상'이다. 화면에도 '예상 궁합'이라고 쓴다.
기준: ① 요리 종류의 어울림 ② 겹치는 주재료 ③ 맛 방향(새콤·크림·매운맛 등) ④ 차가운 요리와 따뜻한 요리.
나중에 '만들어 봤어요' 별점이 쌓이면 실제 결과로 보정할 수 있다."""
from .recipe_util import BASIC_SEASONINGS, normalize_name

BASE = 55
SAME_LABEL = "같은 요리의 두 버전"
SAME_REASONS = ["이름이 같은(비슷한) 요리라 궁합 % 대신 안내해요", "두 레시피의 좋은 점을 모은 버전을 만들어요"]
GOOD, TRY = 70, 45   # 70 이상 잘 어울림(초록), 45~69 새로운 시도(노랑), 45 미만 모험적인 조합(빨강)

# 요리 종류 조합 점수 (순서 무관)
_CATEGORY = {
    ("밥·덮밥·볶음밥", "구이·찜·볶음"): (10, "밥 위에 올리기 좋은 요리예요"),
    ("밥·덮밥·볶음밥", "반찬"): (8, "밥과 반찬이라 한 그릇으로 묶기 좋아요"),
    ("밥·덮밥·볶음밥", "국·탕·찌개"): (6, "국물과 밥이라 국밥처럼 어울려요"),
    ("밥·덮밥·볶음밥", "면"): (-6, "밥과 면, 주식이 두 개예요"),
    ("면", "국·탕·찌개"): (6, "국물에 면을 말기 좋아요"),
    ("면", "반찬"): (6, "면 위에 고명으로 올리기 좋아요"),
    ("면", "구이·찜·볶음"): (6, "면 위에 올리기 좋은 요리예요"),
    ("샐러드", "구이·찜·볶음"): (6, "구운 재료를 샐러드에 곁들이기 좋아요"),
    ("샐러드", "반찬"): (4, "가볍게 곁들이기 좋은 조합이에요"),
    ("샐러드", "국·탕·찌개"): (-10, "샐러드와 국물 요리라 섞기 어려워요"),
    ("국·탕·찌개", "구이·찜·볶음"): (2, ""),
    ("간식·디저트", "샐러드"): (-6, "디저트와 샐러드라 방향이 달라요"),
}
_DESSERT_VS_MEAL = (-32, "디저트와 식사 요리라 어울리기 어려워요")

# 맛 방향 낱말 (재료 이름과 요리 이름에서 찾는다)
FLAVORS = {
    "새콤": ("식초", "레몬", "라임", "토마토", "김치", "유자", "피클", "요거트"),
    "크림": ("우유", "크림", "생크림", "치즈", "버터", "두유", "리소토", "리조또"),
    "매운": ("고추장", "고춧가루", "청양", "고추", "김치", "마라", "할라피뇨", "칠리"),
    "짭짤": ("간장", "된장", "고추장", "김치", "젓갈", "액젓", "굴소스", "베이컨", "햄", "치즈"),
    "고소": ("들기름", "참기름", "깨", "참깨", "견과", "땅콩", "호두", "아몬드", "콩가루", "들깨"),
    "단": ("꿀", "올리고당", "조청", "초콜릿", "잼", "시럽", "바나나", "딸기", "케이크", "쿠키"),
}
_COMPLEMENT = {
    frozenset(("새콤", "크림")): "새콤한 맛과 부드러운 크림이 서로 보완해요",
    frozenset(("매운", "크림")): "매운맛을 크림이 부드럽게 잡아 줘요",
    frozenset(("짭짤", "고소")): "짭짤한 맛에 고소함이 더해져요",
    frozenset(("새콤", "고소")): "새콤함과 고소함이 잘 어울려요",
}
COLD = ("냉", "샐러드", "무침", "카프레제", "빙수", "스무디", "주스", "비빔국수", "냉국", "냉면", "콩국수", "샌드위치")
HOT = ("찌개", "탕", "국", "수프", "스프", "볶음", "구이", "찜", "리소토", "리조또", "전골", "덮밥", "죽", "그라탕")


def profile(r):
    """궁합 계산에 쓰는 레시피 특징 (재료 이름 정리, 맛 방향, 온도)"""
    names = [normalize_name(i.name) for i in r.ingredients]
    main = {n for n in names if n and n not in BASIC_SEASONINGS}
    text = r.title + " " + " ".join(names)
    flavors = {tag for tag, keys in FLAVORS.items() if any(k in text for k in keys)}
    title = r.title.replace(" ", "")
    temp = "cold" if any(k in title for k in COLD) else ("hot" if any(k in title for k in HOT) else None)
    return {"id": r.id, "title": r.title, "category": r.category, "main": main, "flavors": flavors, "temp": temp}


def level_of(score):
    """궁합 점수 → 색 이름 (good 초록 / try 노랑 / bold 빨강), 점수가 없으면 빈 문자열.
    (같은 요리의 두 버전은 score_profiles 가 level 'same' 을 따로 돌려준다)"""
    return "" if score is None else _level(score)[0]


def _level(score):
    if score >= GOOD:
        return "good", "잘 어울려요"
    if score >= TRY:
        return "try", "새로운 시도"
    return "bold", "모험적인 조합"


def score_profiles(a, b):
    """두 레시피 특징 → {score, level, label, reasons}. 같은 레시피면 None."""
    if a["id"] == b["id"]:
        return None
    points = []  # (점수, 이유)
    ca, cb = a["category"], b["category"]
    dessert_vs_meal = "간식·디저트" in (ca, cb) and bool({ca, cb} & {"밥·덮밥·볶음밥", "면", "국·탕·찌개", "반찬", "구이·찜·볶음"})
    if ca == cb:
        points.append((14 if ca != "기타" else 4, f"둘 다 {ca} 요리예요" if ca != "기타" else ""))
    elif dessert_vs_meal:
        points.append(_DESSERT_VS_MEAL)
    else:
        points.append(_CATEGORY.get((ca, cb)) or _CATEGORY.get((cb, ca)) or (0, ""))

    shared = sorted(a["main"] & b["main"])
    if shared:
        points.append((min(18, 6 * len(shared)), f"{'·'.join(shared[:3])}{'이' if _has_final(shared[min(len(shared), 3) - 1]) else '가'} 겹쳐요"))

    for pair, why in ([] if dessert_vs_meal else _COMPLEMENT.items()):  # 디저트와 식사는 맛 보완을 따지지 않는다
        x, y = tuple(pair)
        if (x in a["flavors"] and y in b["flavors"]) or (y in a["flavors"] and x in b["flavors"]):
            points.append((6, why))
    common = (a["flavors"] & b["flavors"]) - {"단"}
    if common:
        points.append((min(6, 3 * len(common)), ""))
    if ("단" in a["flavors"]) != ("단" in b["flavors"]) and ({"매운", "짭짤"} & (a["flavors"] | b["flavors"])):
        points.append((-6, "단맛과 짭짤·매운맛이 부딪힐 수 있어요"))

    if a["temp"] and b["temp"] and a["temp"] != b["temp"]:
        side = {"반찬", "샐러드"} & {ca, cb}
        points.append((-3 if side else -10, "차가운 요리와 따뜻한 요리예요"))
    elif a["temp"] and a["temp"] == b["temp"]:
        points.append((3, ""))  # 둘 다 따뜻한(또는 차가운) 요리

    score = max(5, min(98, BASE + sum(p for p, _ in points)))
    if same_dish(a["title"], b["title"]):
        # 같은 요리의 두 버전은 '궁합'을 따질 조합이 아니다: % 대신 안내를 보여 준다 (점수는 참고로만 남김)
        return {"score": score, "level": "same", "label": SAME_LABEL, "reasons": SAME_REASONS, "same": True}
    reasons = [why for p, why in sorted(points, key=lambda x: -abs(x[0])) if why][:3]
    level, label = _level(score)
    return {"score": score, "level": level, "label": label, "reasons": reasons, "same": False}


def _has_final(word):
    """마지막 글자에 받침이 있는지 (이/가 고르기)"""
    ch = word[-1] if word else ""
    return "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 != 0


def pair_score(a, b):
    return score_profiles(profile(a), profile(b))


def partners(base, pool, limit=5):
    """base 와 궁합이 높은 레시피 (같은 이름·자기 자신 제외). [(recipe, result), ...]"""
    pb = profile(base)
    scored = []
    for r in pool:
        if r.id == base.id or same_dish(r.title, base.title):  # 같은 요리의 다른 버전은 '짝꿍'이 아니다
            continue
        res = score_profiles(pb, profile(r))
        if res:
            scored.append((r, res))
    scored.sort(key=lambda x: (-x[1]["score"], x[0].id))
    return scored[:limit], {r.id: res["score"] for r, res in scored}


def same_dish(t1, t2):
    """이름이 거의 같은 레시피 = 같은 요리의 다른 버전 (한쪽 이름이 다른 쪽에 들어 있음).
    '된장찌개' 와 '차돌 된장찌개', '김치볶음밥' 과 '참치 김치볶음밥'."""
    a, b = "".join((t1 or "").split()), "".join((t2 or "").split())
    return bool(a and b) and (a in b or b in a)


_alike = same_dish


def recommend(lefts, rights, limit=3, seed=0):
    """첫 화면 '오늘의 추천 조합': 궁합이 '잘 어울려요'(70% 이상)인 조합 중 서로 다른 요리 종류끼리를 먼저 고른다
    (같은 종류끼리는 점수는 높아도 뻔하다). seed(날짜)에 따라 상위 후보 안에서 순서를 돌려 날마다 조금씩 바뀌게 한다.
    lefts·rights 는 profile() 목록, 결과는 [(왼쪽 id, 오른쪽 id, 궁합 결과), ...]. 한 레시피는 한 번만 쓴다."""
    same_pool = lefts is rights
    cands = []
    for i, pa in enumerate(lefts):
        for pb in (rights[i + 1:] if same_pool else rights):
            if pa["id"] == pb["id"] or _alike(pa["title"], pb["title"]):
                continue
            res = score_profiles(pa, pb)
            if res and res["score"] >= GOOD:
                cands.append((pa, pb, res))
    cands.sort(key=lambda c: (c[0]["category"] == c[1]["category"], -c[2]["score"], c[0]["id"], c[1]["id"]))
    top = cands[:limit * 6]
    if top:
        k = seed % len(top)
        top = top[k:] + top[:k]
    picked, used = [], set()
    for pa, pb, res in top:
        if pa["id"] in used or pb["id"] in used:
            continue
        picked.append((pa["id"], pb["id"], res))
        used |= {pa["id"], pb["id"]}
        if len(picked) == limit:
            break
    return picked
