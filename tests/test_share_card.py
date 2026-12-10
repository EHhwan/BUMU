"""공유하기: 이미지 카드(PNG), 링크 미리보기(og:image), 상세 화면의 공유 버튼"""
import io

from conftest import login
from PIL import Image

from app.extensions import db
from app.models import Recipe, RecipeSource


def _mix(app, make_recipe, author, a, b):
    rid = make_recipe(author, title="버섯 크림 김치볶음밥", origin="ai_mix")
    with app.app_context():
        r = db.session.get(Recipe, rid)
        ra, rb = db.session.get(Recipe, a), db.session.get(Recipe, b)
        r.sources = [RecipeSource(position=1, source_recipe_id=a, source_title=ra.title, source_author="요리왕"),
                     RecipeSource(position=2, source_recipe_id=b, source_title=rb.title, source_author="요리왕")]
        db.session.commit()
    return rid


def test_card_png_and_og_image(app, client, make_user, make_recipe):
    me = make_user()
    a = make_recipe(me, "김치볶음밥")
    b = make_recipe(me, "대파 달걀 덮밥", ingredients=(("밥", 2, "공기"), ("달걀", 3, "개"), ("대파", 1, "대")))
    mix = _mix(app, make_recipe, me, a, b)
    r = client.get(f"/recipes/{mix}/card.png")
    assert r.status_code == 200 and r.mimetype == "image/png" and "max-age=86400" in r.headers["Cache-Control"]
    assert Image.open(io.BytesIO(r.data)).size == (1200, 630)
    assert client.get(f"/recipes/{mix}/card.png").data == r.data  # 같은 그림 (보관해 둔 것)
    html = client.get(f"/recipes/{mix}").get_data(as_text=True)
    assert f'property="og:image" content="http://localhost/recipes/{mix}/card.png"' in html
    # 공유 버튼: 링크·문구·이미지
    assert f'data-share-url="http://localhost/recipes/{mix}"' in html
    assert "김치볶음밥 + 대파 달걀 덮밥 = 버섯 크림 김치볶음밥 · 버무" in html and f'data-share-image="/recipes/{mix}/card.png"' in html


def test_private_recipe_card_hidden_and_no_share(app, client, make_user, make_recipe):
    me = make_user()
    make_user("other01", "민수")
    secret = make_recipe(me, "비밀 레시피", public=False)
    assert client.get(f"/recipes/{secret}/card.png").status_code == 404
    login(client)
    assert client.get(f"/recipes/{secret}/card.png").status_code == 200  # 내 레시피는 볼 수 있음
    assert "data-share-url" not in client.get(f"/recipes/{secret}").get_data(as_text=True)  # 비공개는 공유 버튼 없음


def test_remote_images_only_from_allowed_hosts(app):
    from app.share_card import _load, _remote_ok
    with app.test_request_context():
        app.config["SUPABASE_URL"] = "https://abcd.supabase.co"
        assert _remote_ok("http://www.foodsafetykorea.go.kr/uploadimg/a.jpg")
        assert _remote_ok("https://abcd.supabase.co/storage/v1/object/public/x.jpg")
        assert not _remote_ok("http://169.254.169.254/latest/meta-data")
        assert not _remote_ok("https://evil.example.com/a.jpg") and not _remote_ok("file:///etc/passwd")
        assert _load("/static/../config.py") is None  # static 밖 파일은 열지 않음
        assert _load("/static/defaults/rice.jpg").size == (800, 600)


def test_long_korean_title_wraps(app):
    from PIL import Image as PImage, ImageDraw
    from app.share_card import _font, _wrap
    with app.app_context():
        d = ImageDraw.Draw(PImage.new("RGB", (10, 10)))
        lines = _wrap(d, "아주아주긴이름의버섯크림김치볶음밥과대파달걀덮밥의만남을축하하는특별한한그릇요리", _font(True, 52), 530, 3)
        assert len(lines) == 3 and lines[-1].endswith("…")
        assert all(d.textlength(x, font=_font(True, 52)) <= 530 for x in lines)


def test_kakao_button_only_with_key(app, client):
    html = client.get("/").get_data(as_text=True)
    assert 'name="kakao-key"' not in html and "data-share-kakao" in html  # 버튼은 있지만 키가 없으면 JS 가 숨김
    app.config["KAKAO_JS_KEY"] = "test-js-key"
    html = client.get("/").get_data(as_text=True)
    assert '<meta name="kakao-key" content="test-js-key">' in html
    assert client.post("/events/share_kakao", headers={"Accept-Language": "ko", "User-Agent": "Mozilla/5.0"}).status_code == 200
