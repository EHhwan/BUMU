"""행동 통계와 믹스 기록 (데이터 쌓기).

- track(): 하루 단위 행동 수 (EventStat). 운영자·로봇은 세지 않는다.
- log_mix(): AI 믹스 한 번을 MixLog 한 줄로 남긴다. 저장·장보기·평가가 생기면 같은 줄을 고친다.
모은 데이터는 /stats 에서 보고, 나중에 예상 궁합 보정·추천·AI 개선에 쓴다."""
from flask import Blueprint, abort, has_request_context, jsonify, request
from sqlalchemy import text

from .extensions import db
from .models import MixLog, utcnow
from .pairing import pair_score
from .stats import BOT_UA, _is_staff, today_kst

bp = Blueprint("events", __name__)

# 통계 화면에 보여 줄 순서와 이름
EVENTS = {
    "home_mix": "첫 화면: 섞어 보기 버튼",
    "home_pantry": "첫 화면: 냉장고 재료로 찾기 버튼",
    "home_showcase": "첫 화면: 믹스 예시 카드",
    "home_combo": "첫 화면: 추천 조합 누름",
    "home_more": "첫 화면: 다른 조합 직접 고르기",
    "mix_quick": "추천 조합 결과 바로 보기",
    "mix_view": "믹스 화면 열기",
    "mix_run": "만들기 누름",
    "mix_ai": "AI로 새로 만듦",
    "mix_cache": "같은 조합 결과로 바로",
    "mix_save": "결과를 내 레시피로 저장",
    "mix_vote_up": "결과 평가 👍",
    "mix_vote_down": "결과 평가 👎",
    "pantry_ai": "보유 재료로 AI 맞춤",
    "pantry_save": "보유 재료 결과 저장",
    "recipe_import": "붙여넣기로 칸 채우기 (AI)",
    "recipe_import_save": "붙여넣기 후 레시피 등록",
    "shop_add": "장보기에 담기",
    "shop_bought": "장보기에서 샀어요",
    "shop_copy": "장보기 목록 복사",
    "share_open": "공유 창 열기",
    "share_kakao": "카카오톡으로 보내기",
    "share_link": "링크 공유·복사",
    "share_image": "공유 이미지 저장",
    "cook_open": "요리 모드 열기",
    "cook_finish": "요리 모드 끝까지",
}


def _human():
    if not has_request_context():  # 명령어(시드 스크립트 등)로 실행할 때는 세지 않는다
        return False
    return not _is_staff() and not BOT_UA.search(request.user_agent.string or "")


def track(name, n=1):
    """오늘 name 행동을 n 번 더한다 (사람 요청만). 바로 저장한다."""
    if name not in EVENTS or not _human():
        return
    db.session.execute(text(
        "INSERT INTO event_stats (day, name, count) VALUES (:d, :n, :c) "
        "ON CONFLICT (day, name) DO UPDATE SET count = event_stats.count + excluded.count"),
        {"d": today_kst().isoformat(), "n": name, "c": int(n)})
    db.session.commit()


def log_mix(a, b, goal, servings, result, cached, user_id=None, draft_id=None, guest_draft_id=None):
    """AI 믹스 결과 한 번을 기록한다 (운영자 사용도 기록: 조합 데이터는 많을수록 좋다. 통계 숫자만 운영자를 뺀다)."""
    score = pair_score(a, b)
    row = MixLog(user_id=user_id, is_guest=user_id is None, recipe_a_id=a.id, recipe_b_id=b.id,
                 title_a=a.title[:100], title_b=b.title[:100], category_a=a.category or "", category_b=b.category or "",
                 goal=(goal or "")[:300], servings=servings, predicted=score["score"] if score and not score.get("same") else None, cached=cached,
                 result_title=str(result.get("title", ""))[:100], draft_id=draft_id, guest_draft_id=guest_draft_id)
    db.session.add(row)
    db.session.commit()
    track("mix_cache" if cached else "mix_ai")
    return row


def log_for_draft(draft_id):
    return db.session.scalar(db.select(MixLog).where(MixLog.draft_id == draft_id).order_by(MixLog.id.desc()).limit(1))


def log_for_guest(gid):
    return db.session.scalar(db.select(MixLog).where(MixLog.guest_draft_id == gid).order_by(MixLog.id.desc()).limit(1))


def set_vote(row, vote):
    """👍(1)·👎(-1). 같은 걸 다시 누르면 취소(None). 통계 숫자는 새로 누를 때만 더한다."""
    vote = None if row.vote == vote else vote
    row.vote, row.voted_at = vote, (utcnow() if vote else None)
    db.session.commit()
    if vote:
        track("mix_vote_up" if vote > 0 else "mix_vote_down")
    return vote


# ---------- 통계 화면 ----------
def event_table(today):
    """행동별 오늘·7일·30일·전체 수 (EVENTS 순서)"""
    from datetime import timedelta

    from sqlalchemy import func

    from .models import EventStat

    def sums(start=None):
        stmt = db.select(EventStat.name, func.sum(EventStat.count)).group_by(EventStat.name)
        if start:
            stmt = stmt.where(EventStat.day >= start)
        return dict(db.session.execute(stmt).all())
    d1, d7, d30, all_ = sums(today), sums(today - timedelta(days=6)), sums(today - timedelta(days=29)), sums()
    return [{"name": k, "label": v, "today": d1.get(k, 0), "week": d7.get(k, 0), "month": d30.get(k, 0), "all": all_.get(k, 0)}
            for k, v in EVENTS.items()]


def mix_summary(days=30):
    """최근 days 일 AI 믹스 기록 요약: 몇 번, 저장·장보기·평가 비율, 👍/👎 별 평균 예상 궁합(궁합 % 가 맞는지 확인), 많이 섞은 조합"""
    from datetime import timedelta

    from sqlalchemy import func

    since = utcnow() - timedelta(days=days)
    base = db.select(MixLog).where(MixLog.created_at >= since).subquery()
    m = db.aliased(MixLog, base)
    row = db.session.execute(db.select(
        func.count(), func.sum(db.case((m.cached.is_(True), 1), else_=0)), func.sum(db.case((m.saved_recipe_id.is_not(None), 1), else_=0)),
        func.sum(db.case((m.shopped.is_(True), 1), else_=0)), func.sum(db.case((m.vote == 1, 1), else_=0)),
        func.sum(db.case((m.vote == -1, 1), else_=0)), func.sum(db.case((m.is_guest.is_(True), 1), else_=0)))).one()
    total = row[0] or 0
    avg = lambda vote: db.session.scalar(db.select(func.avg(m.predicted)).where(m.vote == vote))  # noqa: E731
    top = db.session.execute(db.select(m.title_a, m.title_b, func.count().label("n"), func.avg(m.predicted),
                                       func.sum(db.case((m.vote == 1, 1), else_=0)), func.sum(db.case((m.vote == -1, 1), else_=0)))
                             .group_by(m.title_a, m.title_b).order_by(func.count().desc(), m.title_a).limit(8)).all()
    pct = lambda n: round((n or 0) * 100 / total) if total else 0  # noqa: E731
    up_avg, down_avg = avg(1), avg(-1)
    # AI 가 지은 이름을 저장할 때 바꿨는지 (이름 짓기 지시문을 고칠 근거)
    renamed_where = (m.saved_title != "", m.saved_title != m.result_title)
    titled = db.session.scalar(db.select(func.count()).select_from(m).where(m.saved_title != "")) or 0  # 이 기록을 시작한 뒤 저장한 수
    renamed = db.session.scalar(db.select(func.count()).select_from(m).where(*renamed_where)) or 0
    renames = db.session.execute(db.select(m.result_title, m.saved_title).where(*renamed_where)
                                 .order_by(m.created_at.desc()).limit(8)).all()
    return {"days": days, "total": total, "cached": row[1] or 0, "saved": row[2] or 0, "shopped": row[3] or 0,
            "up": row[4] or 0, "down": row[5] or 0, "guest": row[6] or 0,
            "saved_pct": pct(row[2]), "shopped_pct": pct(row[3]),
            "renamed": renamed, "renamed_pct": round(renamed * 100 / titled) if titled else 0,
            "renames": [{"ai": a, "user": u} for a, u in renames], "voted_pct": pct((row[4] or 0) + (row[5] or 0)),
            "up_avg": round(up_avg) if up_avg is not None else None, "down_avg": round(down_avg) if down_avg is not None else None,
            "top": [{"a": a, "b": b, "n": n, "avg": round(p) if p is not None else None, "up": u or 0, "down": d or 0}
                    for a, b, n, p, u, d in top]}


# 화면에서 눌렀다고만 알려 주는 행동 (복사·공유). 서버에서 일어나는 일이 없어서 브라우저가 따로 알린다.
CLIENT_EVENTS = {"shop_copy", "share_open", "share_kakao", "share_link", "share_image", "cook_open", "cook_finish",
                 "home_mix", "home_pantry", "home_showcase", "home_combo", "home_more"}


@bp.post("/events/<name>")
def client_event(name):
    if name not in CLIENT_EVENTS:
        abort(404)
    track(name)
    return jsonify(ok=True)
