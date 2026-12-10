"""레시피 사진: 작성자가 올리는 대표 사진(1장)과 단계별 사진.

등록·수정 폼에서
- photo: 대표 사진 파일, remove_photo: 대표 사진 빼기
- step: 단계 글 (여러 줄), step_photo: 그 단계에 이미 있던 사진 번호 (단계 줄마다 하나, 없으면 빈칸)
- step_photo_file_N: N 번째 단계 줄의 새 사진 파일 (빈 줄도 세는 화면 순서)
를 받는다. 단계를 지우거나 순서를 바꿔도 사진이 그 단계를 따라가도록, 사진 번호를 줄마다 함께 보낸다.

사진은 먼저 모두 검사(prepare_photo)한 뒤에 레시피를 바꾸므로, 사진 하나가 잘못되면 아무것도 바뀌지 않는다."""
import secrets

from sqlalchemy import or_

from . import storage
from .extensions import db
from .models import RecipePhoto, Review
from .photos import PhotoError, prepare_photo


def read_uploads(form, files):
    """폼 → {main: 새 대표 사진, remove_main, steps: [(남길 사진 번호, 새 사진), …] (최종 단계 순서)}.
    사진이 아니거나 너무 크면 PhotoError (몇 단계 사진인지 알려 준다)."""
    f = files.get("photo")
    try:
        main = prepare_photo(f) if f and f.filename else None
    except PhotoError as e:
        raise PhotoError(f"대표 사진: {e}") from None
    raw_ids = form.getlist("step_photo")
    plan = []
    for i, text in enumerate(form.getlist("step"), start=1):
        if not text.strip():  # 빈 단계 줄은 저장하지 않으므로 사진도 버린다 (parse_recipe_form 과 같은 규칙)
            continue
        f = files.get(f"step_photo_file_{i}")
        try:
            new = prepare_photo(f) if f and f.filename else None
        except PhotoError as e:
            raise PhotoError(f"{len(plan) + 1}단계 사진: {e}") from None
        keep = raw_ids[i - 1] if i - 1 < len(raw_ids) else ""
        plan.append((int(keep) if keep.strip().isdigit() else None, new))
    return {"main": main, "remove_main": bool(form.get("remove_photo")) and main is None, "steps": plan}


def _add(recipe, step, prepared, uploaded):
    data, w, h = prepared
    if storage.enabled():  # 배포: 외부 저장소에 올리고 주소만
        url, key = storage.upload(data, f"recipe-{recipe.id}-{step}-{secrets.token_hex(4)}", folder="recipes")
        uploaded.append(key)
        photo = RecipePhoto(step=step, url=url, key=key, width=w, height=h)
    else:  # 개발·테스트: DB 에
        photo = RecipePhoto(step=step, data=data, width=w, height=h)
    recipe.photos.append(photo)
    return photo


def apply(recipe, up, uploaded):
    """사진 계획을 레시피에 반영한다 (레시피는 이미 flush 되어 id 가 있어야 함).
    uploaded 에는 이번에 새로 올린 저장소 키가 쌓이고(중간에 실패하면 호출한 쪽이 지운다),
    돌려주는 값은 커밋한 뒤 지울 예전 저장소 키. 저장소 업로드가 실패하면 storage.StorageError."""
    existing = {p.id: p for p in recipe.photos}
    drop = []
    main = recipe.main_photo
    if up["main"]:
        if main:
            drop.append(main)
        _add(recipe, 0, up["main"], uploaded)
    elif up["remove_main"] and main:
        drop.append(main)
    kept = set()
    for n, (pid, new) in enumerate(up["steps"], start=1):
        old = existing.get(pid)
        if old is not None and (old.step == 0 or old.id in kept):  # 대표 사진을 단계로 끌어오거나 한 사진을 두 번 쓰지 않게
            old = None
        if new:
            _add(recipe, n, new, uploaded)
        elif old is not None:
            old.step = n
            kept.add(old.id)
    drop += [p for p in existing.values() if p.step > 0 and p.id not in kept and p not in drop]
    old_keys = [p.key for p in drop if p.key]
    for p in drop:
        recipe.photos.remove(p)
    db.session.flush()
    m = recipe.main_photo
    recipe.main_photo_url = m.src if m else None
    return old_keys


def storage_keys(recipe_ids_select):
    """레시피들에 딸린 외부 저장소 사진 키: 작성자 사진 + 후기 사진 (레시피를 지운 뒤 저장소에서도 지우려고)"""
    keys = list(db.session.scalars(db.select(RecipePhoto.key).where(
        RecipePhoto.recipe_id.in_(recipe_ids_select), RecipePhoto.key.is_not(None))))
    keys += db.session.scalars(db.select(Review.photo_key).where(
        Review.recipe_id.in_(recipe_ids_select), Review.photo_key.is_not(None)))
    return keys


def user_storage_keys(user_id, recipe_ids_select):
    """회원 탈퇴: 그 회원 레시피의 사진 + 그 회원이 다른 레시피에 남긴 후기 사진"""
    keys = list(db.session.scalars(db.select(RecipePhoto.key).where(
        RecipePhoto.recipe_id.in_(recipe_ids_select), RecipePhoto.key.is_not(None))))
    keys += db.session.scalars(db.select(Review.photo_key).where(
        or_(Review.user_id == user_id, Review.recipe_id.in_(recipe_ids_select)), Review.photo_key.is_not(None)))
    return keys
