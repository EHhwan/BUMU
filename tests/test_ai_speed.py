"""AI 속도 개선: 작업별 생각 단계·모델, 응답 시간 기록, 짧아진 프롬프트, 새 Gemini 패키지 연결"""
import json

from app import ai
from app.models import AIRun, db
from conftest import ADAPT_ANSWER, MIX_ANSWER, login

UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"}


class _Recorder:
    """generate_content 에 넘어온 설정을 기록하는 가짜 모델"""
    def __init__(self, answer, errors=()):
        self.answer, self.errors, self.calls = answer, list(errors), []

    def generate_content(self, prompt, **kw):
        self.calls.append(kw)
        if self.errors:
            raise self.errors.pop(0)
        return type("R", (), {"text": json.dumps(self.answer, ensure_ascii=False)})()


def _runs(app):
    with app.app_context():
        return db.session.scalars(db.select(AIRun).order_by(AIRun.id)).all()


def test_task_settings_defaults_and_env(monkeypatch):
    for k in ("GEMINI_MODEL", "GEMINI_MODEL_IMPORT", "GEMINI_THINKING_MIX", "GEMINI_THINKING_IMPORT"):
        monkeypatch.delenv(k, raising=False)
    assert ai.task_settings("mix") == (ai.DEFAULT_MODEL, "low")
    assert ai.task_settings("import") == (ai.DEFAULT_MODEL, "minimal")
    assert ai.task_settings("general") == (ai.DEFAULT_MODEL, "")  # 모델 기본값: 설정을 보내지 않음
    monkeypatch.setenv("GEMINI_MODEL", "gemini-x")
    monkeypatch.setenv("GEMINI_MODEL_IMPORT", "gemini-x-lite")
    monkeypatch.setenv("GEMINI_THINKING_MIX", "DEFAULT")
    monkeypatch.setenv("GEMINI_THINKING_IMPORT", "아무거나")
    assert ai.task_settings("mix") == ("gemini-x", "")
    assert ai.task_settings("import") == ("gemini-x-lite", "")  # 모르는 값은 기본값으로
    assert ai.task_settings("adapt") == ("gemini-x", "low")


def test_mix_sends_task_settings_and_json(monkeypatch):
    m = _Recorder(MIX_ANSWER)
    monkeypatch.setattr(ai, "_model", m)
    monkeypatch.delenv("GEMINI_THINKING_MIX", raising=False)
    ai.ask_json("프롬프트", task="mix")
    assert m.calls[0]["thinking"] == "low" and m.calls[0]["json_mode"] is True


def test_thinking_rejected_falls_back_once(monkeypatch):
    monkeypatch.setattr(ai, "_no_thinking_models", set())
    m = _Recorder(ADAPT_ANSWER, [RuntimeError("400 INVALID_ARGUMENT. Thinking level is not supported for this model.")])
    monkeypatch.setattr(ai, "_model", m)
    assert ai.ask_json("프롬프트", task="adapt")["title"] == ADAPT_ANSWER["title"]
    assert [c["thinking"] for c in m.calls] == ["low", ""]
    ai.ask_json("프롬프트", task="adapt")
    assert m.calls[-1]["thinking"] == ""  # 한 번 거절된 모델에는 다시 보내지 않는다


def test_runs_recorded_in_request(app, client, make_user, fake_ai):
    """화면에서 AI 를 부르면 작업·모델·생각 단계·걸린 시간이 기록된다. 실패도 종류와 함께 남는다."""
    make_user("cook01")
    login(client)
    fake_ai({"not_recipe": True})
    text = "김치볶음밥 만드는 법. 김치 한 컵, 밥 두 공기. 김치를 볶다가 밥을 넣고 볶아요."
    client.post("/recipes/new/import", data={"paste": text}, headers=UA)
    fake_ai(exc=RuntimeError("504 Deadline Exceeded"))
    client.post("/recipes/new/import", data={"paste": text}, headers=UA)
    runs = _runs(app)
    assert [(r.task, r.thinking, r.ok, r.error) for r in runs] == [("import", "minimal", True, ""), ("import", "minimal", False, "timeout")]
    assert all(r.ms >= 0 and r.model for r in runs)


def test_no_record_outside_app(monkeypatch):
    monkeypatch.setattr(ai, "_model", _Recorder(ADAPT_ANSWER))
    assert ai.ask("프롬프트")  # 앱 밖(스크립트)에서는 기록 없이 동작


def test_stats_shows_ai_speed(app, client, make_user):
    app.config["ADMIN_USERNAMES"] = {"boss01"}
    make_user("boss01")
    with app.app_context():
        for ms in (1000, 2000, 3000, 4000, 30000):
            db.session.add(AIRun(task="mix", model="gemini-test", thinking="low", ms=ms))
        db.session.add(AIRun(task="mix", model="gemini-test", thinking="low", ms=60000, ok=False, error="timeout"))
        db.session.commit()
        from app.stats import ai_speed
        row = ai_speed()["rows"][0]
    assert (row["task"], row["n"], row["avg"], row["p50"], row["p90"], row["fail_pct"]) == ("AI 믹스", 6, 8.0, 3.0, 30.0, 17)
    login(client, "boss01")
    html = client.get("/stats").get_data(as_text=True)
    assert "AI 응답 시간" in html and "gemini-test · low" in html


def test_mix_prompt_is_shorter():
    from types import SimpleNamespace as N
    r = N(title="김치찌개", description="", servings=2, cook_time_min=20, category="한식",
          ingredients=[N(name="김치", quantity=200, unit="g")], steps=[N(content="끓인다")])
    p = ai.mix_prompt(r, r, "", 2)
    assert "keep" not in p and "최대 6개" in p
    assert "\n " not in p.split("[레시피 A · 내 레시피]")[1].split("[레시피 B")[0]  # 레시피 데이터는 공백 없이


def test_gemini_model_builds_config(monkeypatch):
    """새 패키지(google-genai) 설정이 제대로 만들어지는지 (실제 연결 없이)"""
    m = ai.GeminiModel("test-key")
    seen = {}
    monkeypatch.setattr(m.client.models, "generate_content", lambda **kw: seen.update(kw) or "ok")
    assert m.generate_content("안녕", model="gemini-test", thinking="minimal", json_mode=True) == "ok"
    cfg = seen["config"]
    assert seen["model"] == "gemini-test" and seen["contents"] == "안녕"
    assert cfg.response_mime_type == "application/json" and cfg.thinking_config.thinking_level.value == "MINIMAL"
    m.generate_content("안녕", model="gemini-test")
    assert seen["config"].thinking_config is None and seen["config"].response_mime_type is None
