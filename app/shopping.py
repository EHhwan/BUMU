"""장보기 목록: 부족한 재료 담기 → 체크(샀어요)하면 보유 재료로 자동 이동 → 다 떨어지면 다시 장보기로.

담는 곳: AI 결과(믹스·보유 재료 맞춤), 레시피 상세, 장보기 화면에서 직접, 보유 재료의 '다 떨어졌어요'.
이미 보유 재료에 있는 것과 소금·간장 같은 기본 양념은 빼고 담는다."""
import re

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import events
from .auth import _safe_next
from .extensions import db
from .models import AIDraft, PantryItem, ShoppingItem, utcnow
from .recipe_util import BASIC_SEASONINGS, format_amount, normalize_name, parse_quantity
from .services import visible_recipe_or_404

bp = Blueprint("shopping", __name__)

MAX_ITEMS = 100
PANTRY_MAX = 60  # pantry.MAX_SAVED 와 같게 (순환 import 를 피해 숫자로)


def _pantry_keys():
    return {normalize_name(n) for n in db.session.scalars(db.select(PantryItem.name).where(PantryItem.user_id == current_user.id))}


_AMOUNT = re.compile(r"\s*(\d+(?:\.\d+)?|\d+\s*/\s*\d+|\d+\s+\d+\s*/\s*\d+)\s*([^\d\s+~]*)\s*")


def _parse_amount(text):
    m = _AMOUNT.fullmatch(text or "")
    if not m:
        return None
    try:
        return parse_quantity(m.group(1)), m.group(2)
    except ValueError:
        return None


def merge_amount(old, new):
    """'100g' + '50g' → '150g' (단위가 같으면 더한다). 단위가 다르거나 숫자가 아니면 '100g + 1개' 처럼 이어 붙인다."""
    if not new:
        return old
    if not old:
        return new[:60]
    parts = old.split(" + ")
    added = _parse_amount(new)
    if added:
        for i, part in enumerate(parts):
            cur = _parse_amount(part)
            if cur and cur[1] == added[1]:
                parts[i] = format_amount(cur[0] + added[0], added[1])
                return " + ".join(parts)[:60]
    if not added and new in parts:  # '약간' 같은 글자는 한 번만
        return old
    joined = f"{old} + {new}"
    return joined if len(joined) <= 60 else old


def _join(old, new, limit, sep=" · "):
    if not new or new in old.split(sep):
        return old
    joined = f"{old}{sep}{new}" if old else new
    return joined if len(joined) <= limit else old


def add_items(items, source="", skip_owned=True):
    """items: [(이름, 양 글자)]. 돌려주는 값: (담은 수, 이미 가진 재료 수, 뺀 기본 양념 수)
    skip_owned=False 면(직접 입력) 기본 양념·가진 재료라도 그대로 담는다."""
    have = _pantry_keys() if skip_owned else set()
    rows = {r.key: r for r in db.session.scalars(db.select(ShoppingItem).where(ShoppingItem.user_id == current_user.id))}
    added = owned = basic = 0
    for name, amount in items:
        name = (name or "").strip()[:40]
        key = normalize_name(name)[:40]
        if not key:
            continue
        if skip_owned and key in BASIC_SEASONINGS:
            basic += 1
            continue
        if key in have:
            owned += 1
            continue
        row = rows.get(key)
        if row and not row.checked:  # 이미 담겨 있으면 양과 레시피 이름만 이어 붙인다
            row.amount = merge_amount(row.amount, amount)
            row.sources = _join(row.sources, source[:60], 200)
        elif row:  # 예전에 샀던 것을 다시 사야 하면 새로 담긴 것처럼
            row.checked, row.checked_at, row.added_to_pantry = False, None, False
            row.amount, row.sources, row.created_at = amount[:60], source[:60], utcnow()
        else:
            if len(rows) >= MAX_ITEMS:
                flash(f"장보기 목록은 {MAX_ITEMS}개까지 담을 수 있어요. 산 것을 지운 뒤 다시 담아 주세요.", "warning")
                break
            row = ShoppingItem(user_id=current_user.id, name=name, key=key, amount=amount[:60], sources=source[:60])
            db.session.add(row)
            rows[key] = row
        added += 1
    db.session.commit()
    if added:
        events.track("shop_add", added)
    return added, owned, basic


def _flash_added(added, owned, basic):
    parts = []
    if added:
        parts.append(f"장보기에 {added}개 담았어요.")
    else:
        parts.append("새로 담을 재료가 없어요.")
    if owned:
        parts.append(f"이미 가진 재료 {owned}개는 뺐어요.")
    if basic:
        parts.append(f"소금·간장 같은 기본 양념 {basic}개는 뺐어요.")
    flash(" ".join(parts), "success" if added else "info")


def _amounts(ingredients, factor=1.0):
    out = []
    for i in ingredients:
        get = i.get if isinstance(i, dict) else (lambda k, i=i: getattr(i, k))
        out.append((get("name"), format_amount(get("quantity"), get("unit") or "", factor).strip()))
    return out


def _back(default):
    return redirect(_safe_next(request.form.get("next")) or default)


# ---------- 담기 ----------
@bp.post("/shopping/add/draft/<int:draft_id>")
@login_required
def add_from_draft(draft_id):
    """AI 결과에서 담기: 믹스는 결과 재료 중 없는 것, 보유 재료 맞춤은 '사야 할 재료'"""
    d = db.session.get(AIDraft, draft_id)
    if d is None or d.user_id != current_user.id:
        abort(404)
    data = d.data
    items = data.get("still_needed") if d.kind == "ai_pantry" else data.get("ingredients")
    result = add_items(_amounts(items or []), data.get("title", ""))
    if d.kind == "ai_mix" and result[0]:
        log = events.log_for_draft(d.id)
        if log:
            log.shopped = True
            db.session.commit()
    _flash_added(*result)
    return _back(url_for("mix.draft", draft_id=d.id))


@bp.post("/shopping/add/recipe/<int:recipe_id>")
@login_required
def add_from_recipe(recipe_id):
    r = visible_recipe_or_404(recipe_id)
    servings = min(20, max(1, request.form.get("servings", type=int) or r.servings))
    _flash_added(*add_items(_amounts(r.ingredients, servings / (r.servings or 1)), r.title))
    return _back(url_for("recipes.detail", recipe_id=r.id))


@bp.post("/shopping/add")
@login_required
def add_manual():
    names = [n.strip() for n in (request.form.get("name") or "").replace("\n", ",").split(",") if n.strip()]
    if not names:
        flash("담을 재료 이름을 입력해 주세요.", "danger")
        return redirect(url_for("shopping.index"))
    amount = (request.form.get("amount") or "").strip()[:60] if len(names) == 1 else ""
    added, _, _ = add_items([(n, amount) for n in names[:20]], (request.form.get("source") or "").strip()[:60], skip_owned=False)
    flash(f"장보기에 {added}개 담았어요." if added else "이미 장보기 목록에 있어요.", "success" if added else "info")
    return redirect(url_for("shopping.index"))


# ---------- 장보기 화면 ----------
@bp.route("/shopping")
@login_required
def index():
    rows = db.session.scalars(db.select(ShoppingItem).where(ShoppingItem.user_id == current_user.id)
                              .order_by(ShoppingItem.checked, ShoppingItem.created_at, ShoppingItem.id)).all()
    return render_template("shopping/index.html", todo=[r for r in rows if not r.checked], done=[r for r in rows if r.checked])


def _mine_or_404(item_id):
    row = db.session.get(ShoppingItem, item_id)
    if row is None or row.user_id != current_user.id:
        abort(404)
    return row


def _buy(row):
    """샀어요: 체크하고, 보유 재료에 없으면 넣는다. 돌려주는 값: 보유 재료에 새로 넣었는지"""
    row.checked, row.checked_at = True, utcnow()
    if row.key in _pantry_keys():
        return False
    count = db.session.scalar(db.select(db.func.count(PantryItem.id)).where(PantryItem.user_id == current_user.id))
    if count >= PANTRY_MAX:
        return False
    db.session.add(PantryItem(user_id=current_user.id, name=row.name))
    row.added_to_pantry = True
    return True


def _unbuy(row):
    """체크 해제: 체크할 때 보유 재료에 넣었던 것이면 다시 뺀다"""
    if row.added_to_pantry:
        for p in db.session.scalars(db.select(PantryItem).where(PantryItem.user_id == current_user.id)):
            if normalize_name(p.name) == row.key:
                db.session.delete(p)
    row.checked, row.checked_at, row.added_to_pantry = False, None, False


@bp.post("/shopping/<int:item_id>/toggle")
@login_required
def toggle(item_id):
    row = _mine_or_404(item_id)
    moved = False
    if row.checked:
        _unbuy(row)
        message = f"‘{row.name}’ 체크를 풀었어요."
    else:
        moved = _buy(row)
        message = f"‘{row.name}’ 샀어요!" + (" 보유 재료에 넣었어요." if moved else "")
    db.session.commit()
    if row.checked:
        events.track("shop_bought")
    if request.accept_mimetypes.best == "application/json":
        left = db.session.scalar(db.select(db.func.count(ShoppingItem.id)).where(
            ShoppingItem.user_id == current_user.id, ShoppingItem.checked.is_(False)))
        return jsonify(checked=row.checked, moved=moved, message=message, left=left)
    flash(message, "success")
    return redirect(url_for("shopping.index"))


@bp.post("/shopping/check-all")
@login_required
def check_all():
    rows = db.session.scalars(db.select(ShoppingItem).where(ShoppingItem.user_id == current_user.id, ShoppingItem.checked.is_(False))).all()
    moved = sum(1 for r in rows if _buy(r))
    db.session.commit()
    if rows:
        events.track("shop_bought", len(rows))
    flash(f"{len(rows)}개를 모두 샀어요. 보유 재료에 {moved}개 넣었어요." if rows else "체크할 재료가 없어요.", "success" if rows else "info")
    return redirect(url_for("shopping.index"))


@bp.post("/shopping/clear-checked")
@login_required
def clear_checked():
    n = db.session.execute(db.delete(ShoppingItem).where(ShoppingItem.user_id == current_user.id, ShoppingItem.checked.is_(True))).rowcount
    db.session.commit()
    flash(f"산 재료 {n}개를 목록에서 지웠어요. (보유 재료에는 그대로 있어요)" if n else "지울 산 재료가 없어요.", "info")
    return redirect(url_for("shopping.index"))


@bp.post("/shopping/clear-all")
@login_required
def clear_all():
    """장보기 목록을 모두 비운다. 이미 보유 재료로 옮겨진 재료는 보유 재료에 그대로 둔다."""
    n = db.session.execute(db.delete(ShoppingItem).where(ShoppingItem.user_id == current_user.id)).rowcount
    db.session.commit()
    flash(f"장보기 목록 {n}개를 모두 지웠어요. (보유 재료에는 그대로 있어요)" if n else "지울 재료가 없어요.", "info")
    return redirect(url_for("shopping.index"))


@bp.post("/shopping/<int:item_id>/delete")
@login_required
def delete(item_id):
    row = _mine_or_404(item_id)
    db.session.delete(row)
    db.session.commit()
    if request.accept_mimetypes.best == "application/json":
        return jsonify(deleted=True)
    flash(f"‘{row.name}’을(를) 목록에서 뺐어요.", "info")
    return redirect(url_for("shopping.index"))


# ---------- 보유 재료 → 다 떨어졌어요 ----------
@bp.post("/pantry/saved/<int:item_id>/used-up")
@login_required
def used_up(item_id):
    p = db.session.get(PantryItem, item_id)
    if p is None or p.user_id != current_user.id:
        abort(404)
    name = p.name
    db.session.delete(p)
    db.session.commit()
    key = normalize_name(name)[:40]
    row = db.session.scalar(db.select(ShoppingItem).filter_by(user_id=current_user.id, key=key))
    if row:
        row.checked, row.checked_at, row.added_to_pantry = False, None, False
    else:
        db.session.add(ShoppingItem(user_id=current_user.id, name=name[:40], key=key, sources="다 떨어짐"))
    db.session.commit()
    events.track("shop_add")
    flash(f"‘{name}’을(를) 보유 재료에서 빼고 장보기에 담았어요.", "success")
    return _back(url_for("pantry.index"))
