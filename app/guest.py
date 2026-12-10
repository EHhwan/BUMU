"""로그인하지 않은 사람의 AI 믹스 체험: 하루 횟수 제한과 체험 결과 보관.

- 횟수: 같은 브라우저(세션) 하루 GUEST_DAILY_LIMIT 번. 쿠키를 지워 가며 쓰는 것을 막으려고 같은 IP 는 하루
  GUEST_IP_DAILY_LIMIT 번까지 (학교·카페처럼 여러 명이 IP 하나를 함께 쓰는 곳을 생각해 조금 넉넉하게).
  무료 AI 사용량을 지키려고 체험 전체도 1분에 GUEST_GLOBAL_PER_MIN 번까지.
- '하루'는 한국 날짜 기준 (자정에 다시 채워짐).
- IP 는 원래 값을 저장하지 않고 SECRET_KEY 를 섞은 해시만 저장한다."""
import hashlib
import json
import secrets
from datetime import datetime, time, timedelta

from flask import current_app, request, session
from sqlalchemy import func

from .extensions import db
from .models import GuestAICall, GuestDraft, utcnow

GUEST_DAILY_LIMIT = 3
GUEST_IP_DAILY_LIMIT = 10
GUEST_GLOBAL_PER_MIN = 10


def _today_start_utc():
    kst_now = utcnow() + timedelta(hours=9)
    return datetime.combine(kst_now.date(), time()) - timedelta(hours=9)


def session_key():
    """이 브라우저의 체험용 번호 (로그인 쿠키와 같은 서명된 세션 쿠키에 보관)"""
    key = session.get("guest_id")
    if not key:
        key = session["guest_id"] = secrets.token_hex(16)
    return key


def ip_key():
    ip = request.remote_addr or "unknown"
    return hashlib.sha256(f"{current_app.config['SECRET_KEY']}|{ip}".encode()).hexdigest()[:32]


def _count(*where):
    return db.session.scalar(db.select(func.count(GuestAICall.id)).where(*where))


def remaining_today():
    """오늘 이 브라우저가 더 쓸 수 있는 횟수"""
    since = _today_start_utc()
    used = _count(GuestAICall.session_key == session_key(), GuestAICall.at >= since)
    return max(0, GUEST_DAILY_LIMIT - used)


KEEP_DAYS = 30


def try_use():
    """체험 1회를 쓸 수 있으면 기록하고 (기록 id, None), 아니면 (None, 이유) — 이유: 'daily' | 'busy'"""
    since = _today_start_utc()
    s, ip = session_key(), ip_key()
    if (_count(GuestAICall.session_key == s, GuestAICall.at >= since) >= GUEST_DAILY_LIMIT
            or _count(GuestAICall.ip_key == ip, GuestAICall.at >= since) >= GUEST_IP_DAILY_LIMIT):
        return None, "daily"
    if _count(GuestAICall.at >= utcnow() - timedelta(seconds=60)) >= GUEST_GLOBAL_PER_MIN:
        return None, "busy"
    # 오래된 체험 기록은 지운다 (개인정보 처리방침: 30일 보관)
    db.session.execute(db.delete(GuestAICall).where(GuestAICall.at < utcnow() - timedelta(days=KEEP_DAYS)))
    call = GuestAICall(session_key=s, ip_key=ip)
    db.session.add(call)
    db.session.commit()
    return call.id, None


def refund(call_id):
    """AI 가 실패하면 그 1회는 세지 않는다"""
    call = db.session.get(GuestAICall, call_id)
    if call:
        db.session.delete(call)
        db.session.commit()


def new_guest_draft(payload, sources, goal):
    d = GuestDraft(token=secrets.token_hex(16), payload=json.dumps(payload, ensure_ascii=False),
                   sources=json.dumps(sources, ensure_ascii=False), goal=goal)
    db.session.add(d)
    db.session.commit()
    return d


def guest_draft_or_none(draft_id, token):
    d = db.session.get(GuestDraft, draft_id)
    if d is None or not token or not secrets.compare_digest(d.token, token):
        return None
    return d
