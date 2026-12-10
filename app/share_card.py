"""공유 이미지 카드 (1200×630 PNG): 인스타·카톡·SNS 에 올리거나 링크 미리보기(og:image)로 쓴다.

왼쪽에 사진(AI 믹스면 원본 두 레시피 반반), 오른쪽에 'A + B', 결과 요리 이름, 예상 궁합, 별점, bumu.kr.
글꼴은 Pretendard(OFL, static/fonts). 만든 그림은 앱 안에 잠깐 보관해서 같은 레시피는 다시 그리지 않는다."""
import io
import os
import re
import urllib.request
from collections import OrderedDict
from urllib.parse import urlsplit

from flask import Blueprint, current_app, make_response
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .extensions import db
from .models import RecipePhoto, Review
from .pairing import pair_score
from .services import recipe_image, review_stats, visible_recipe_or_404

bp = Blueprint("cards", __name__)

W, H = 1200, 630
BG, INK, MUTED, LAVENDER = (255, 250, 240), (31, 29, 25), (92, 87, 78), (71, 54, 127)
LEVEL_COLORS = {"good": ((227, 244, 236), (31, 122, 82)), "try": ((251, 240, 211), (138, 101, 8)), "bold": ((253, 228, 225), (179, 38, 30)),
                "same": ((239, 234, 253), (83, 64, 166))}
CACHE_MAX = 64
REMOTE_HOSTS = ("foodsafetykorea.go.kr",)  # 사진을 가져와도 되는 바깥 주소 (+ 설정한 Supabase)
MAX_REMOTE = 4 * 1024 * 1024


def _font(bold, size):
    path = os.path.join(current_app.static_folder, "fonts", "Pretendard-Bold.otf" if bold else "Pretendard-Regular.otf")
    return ImageFont.truetype(path, size)


def _remote_ok(url):
    host = (urlsplit(url).hostname or "").lower()
    supabase = (urlsplit(current_app.config.get("SUPABASE_URL") or "").hostname or "").lower()
    return urlsplit(url).scheme in ("http", "https") and (
        any(host == h or host.endswith("." + h) for h in REMOTE_HOSTS) or (supabase and host == supabase))


def _load(src):
    """사진 주소 → PIL 이미지 (못 열면 None). 우리 사이트의 기본 그림·후기 사진, 허용한 바깥 주소만 연다."""
    try:
        if src.startswith("/static/"):
            path = os.path.normpath(os.path.join(current_app.static_folder, src[len("/static/"):]))
            if not path.startswith(os.path.normpath(current_app.static_folder)):
                return None
            return Image.open(path).convert("RGB")
        m = re.fullmatch(r"/recipes/photos/(\d+)\.jpg", src)
        if m:  # 작성자가 올린 사진 (DB 에 저장된 경우)
            p = db.session.get(RecipePhoto, int(m.group(1)))
            if p and p.url:
                return _load(p.url)
            return Image.open(io.BytesIO(p.data)).convert("RGB") if p and p.data else None
        m = re.fullmatch(r"(?:/recipes)?/reviews/(\d+)/photo\.jpg(?:\?.*)?", src)
        if m:
            v = db.session.get(Review, int(m.group(1)))
            if v and v.photo_url:
                return _load(v.photo_url)
            return Image.open(io.BytesIO(v.photo.data)).convert("RGB") if v and v.photo else None
        if _remote_ok(src):
            req = urllib.request.Request(src, headers={"User-Agent": "bumu-card/1.0"})
            with urllib.request.urlopen(req, timeout=3) as res:  # noqa: S310 (허용한 주소만)
                data = res.read(MAX_REMOTE + 1)
            if len(data) > MAX_REMOTE:
                return None
            return Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:  # 사진이 깨졌거나 바깥 서버가 느리면 기본 그림으로
        return None
    return None


def _photo(src, fallback, size):
    img = _load(src) or _load(fallback) or Image.new("RGB", size, (245, 240, 224))
    return ImageOps.fit(img, size, Image.LANCZOS)


def _wrap(draw, text, font, width, max_lines):
    """한국어 줄바꿈: 띄어쓰기 기준으로 나누고, 한 단어가 너무 길면 글자 단위로. 넘치면 마지막 줄 끝에 …"""
    words, lines, line = text.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width:
            line = trial
            continue
        if line:
            lines.append(line)
        line = ""
        for ch in word:
            if draw.textlength(line + ch, font=font) > width:
                lines.append(line)
                line = ch
            else:
                line += ch
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and draw.textlength(last + "…", font=font) > width:
            last = last[:-1]
        lines = lines[:max_lines - 1] + [last + "…"]
    return lines


def _pill(draw, x, y, text, font, bg, fg):
    w = draw.textlength(text, font=font)
    draw.rounded_rectangle((x, y, x + w + 36, y + 52), radius=26, fill=bg)
    draw.text((x + 18, y + 26), text, font=font, fill=fg, anchor="lm")
    return x + w + 36


def render(r, review=None):
    canvas = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(canvas)

    # 왼쪽 사진 (둥근 모서리)
    box = (40, 40, 560, 590)
    pw, ph = box[2] - box[0], box[3] - box[1]
    photo = Image.new("RGB", (pw, ph), (245, 240, 224))
    img = recipe_image(r, review)
    if img["split"]:
        half = (pw - 4) // 2
        for i, h in enumerate(img["split"][:2]):
            photo.paste(_photo(h["src"], h["fallback"], (half, ph)), (i * (half + 4), 0))
    else:
        photo.paste(_photo(img["src"], img["fallback"], (pw, ph)), (0, 0))
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw, ph), radius=32, fill=255)
    canvas.paste(photo, box[:2], mask)
    if img["split"]:
        cx, cy = box[0] + pw // 2, box[1] + ph // 2
        draw.ellipse((cx - 30, cy - 30, cx + 30, cy + 30), fill=(255, 253, 247))
        draw.text((cx, cy - 2), "+", font=_font(True, 40), fill=LAVENDER, anchor="mm")

    # 오른쪽 글
    x, right = 620, 1150
    width = right - x
    draw.text((x, 78), "버무", font=_font(True, 34), fill=INK, anchor="ls")
    draw.text((x + 76, 78), "레시피를 버무리다", font=_font(False, 24), fill=MUTED, anchor="ls")
    y = 128
    titles = [s.source_title for s in r.sources][:2] if r.origin == "ai_mix" else []
    if len(titles) == 2:
        f = _font(False, 28)
        for line in _wrap(draw, f"{titles[0]} + {titles[1]}", f, width, 2):
            draw.text((x, y), line, font=f, fill=LAVENDER, anchor="lt")
            y += 40
        y += 10
    f = _font(True, 60 if len(r.title) <= 12 else 52)
    for line in _wrap(draw, r.title, f, width, 3):
        draw.text((x, y), line, font=f, fill=INK, anchor="lt")
        y += f.size + 14
    y += 14

    pills = []
    srcs = [s.source_recipe for s in r.sources][:2] if len(titles) == 2 else []
    if len(srcs) == 2 and all(srcs):
        p = pair_score(srcs[0], srcs[1])
        if p:
            bg, fg = LEVEL_COLORS[p["level"]]
            pills.append((p["label"] if p.get("same") else f"예상 궁합 {p['score']}%", bg, fg))
    if review and review.get("count"):
        pills.append((f"별점 {review['avg']} · {review['count']}명이 만들어 봤어요", (245, 240, 224), INK))
    px = x
    f = _font(True, 26)
    for text, bg, fg in pills:
        if px + draw.textlength(text, font=f) + 36 > right:
            break
        px = _pill(draw, px, y, text, f, bg, fg) + 12

    draw.text((x, 560), "bumu.kr", font=_font(True, 30), fill=INK, anchor="ls")
    draw.text((x + 134, 560), "두 레시피를 AI로 섞어 보세요", font=_font(False, 22), fill=MUTED, anchor="ls")

    out = io.BytesIO()
    canvas.save(out, "PNG", optimize=True)
    return out.getvalue()


def card_png(r):
    review = review_stats([r.id]).get(r.id)
    key = (r.id, r.updated_at, r.main_photo_url, (review or {}).get("photo_url"), (review or {}).get("count"), (review or {}).get("avg"))
    cache = current_app.extensions.setdefault("bumu_cards", OrderedDict())
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    data = render(r, review)
    cache[key] = data
    while len(cache) > CACHE_MAX:
        cache.popitem(last=False)
    return data


@bp.route("/recipes/<int:recipe_id>/card.png")
def card(recipe_id):
    r = visible_recipe_or_404(recipe_id)
    resp = make_response(card_png(r))
    resp.mimetype = "image/png"
    resp.headers["Cache-Control"] = "public, max-age=86400" if r.is_public else "private, max-age=600"
    return resp
