"""AI 믹스 결과 저장 (같은 조합은 바로 보여 주기). AI 를 부르지 않으니 기다림이 없고 무료 사용량도 아낀다."""
import hashlib
import json
from datetime import timedelta

from sqlalchemy.exc import IntegrityError

from .extensions import db
from .models import MixCache, utcnow

MAX_AGE_DAYS = 30
VERSION = 3  # 프롬프트나 결과 형식을 바꾸면 올려서 예전 결과를 쓰지 않게 한다


def _stamp(r):
    return f"{r.id}:{r.updated_at.isoformat() if r.updated_at else ''}"


def cache_key(a, b, goal, servings):
    """A·B 순서, 원본 수정 시각, 인분, 목표(띄어쓰기·대소문자 무시)가 모두 같아야 같은 열쇠"""
    norm_goal = " ".join((goal or "").split()).lower()
    raw = f"v{VERSION}|{_stamp(a)}|{_stamp(b)}|{servings}|{norm_goal}"
    return hashlib.sha256(raw.encode()).hexdigest()


def get(a, b, goal, servings):
    row = db.session.get(MixCache, cache_key(a, b, goal, servings))
    if row is None or row.created_at < utcnow() - timedelta(days=MAX_AGE_DAYS):
        return None
    row.hits += 1
    db.session.commit()
    return json.loads(row.payload)


def ready(a, b, goal="", servings=None):
    """이 조합의 결과가 저장돼 있는지만 본다 (사용 횟수는 세지 않음). servings 가 없으면 A 의 인분."""
    servings = servings or a.servings or 2
    row = db.session.get(MixCache, cache_key(a, b, goal, servings))
    return row is not None and row.created_at >= utcnow() - timedelta(days=MAX_AGE_DAYS)


def put(a, b, goal, servings, result):
    key = cache_key(a, b, goal, servings)
    row = db.session.get(MixCache, key)
    if row:
        row.payload, row.created_at = json.dumps(result, ensure_ascii=False), utcnow()
    else:
        db.session.add(MixCache(key=key, payload=json.dumps(result, ensure_ascii=False)))
    try:
        db.session.commit()
    except IntegrityError:  # 동시에 같은 조합을 저장한 경우
        db.session.rollback()
