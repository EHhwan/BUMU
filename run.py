"""실행 파일.
- 내 노트북: python run.py → http://127.0.0.1:5000
- 배포(Render): gunicorn run:app (render.yaml 참고)
"""
import os

from app import create_app

app = create_app()

# 예시 데이터(seed_demo.py)는 서버를 켤 때 자동으로 넣지 않는다. 공개 서비스에서 비밀번호가 알려진 예시 계정이
# 다시 생기지 않게 하기 위해서다. 내 컴퓨터에서 개발할 때만 python seed_demo.py 로 직접 넣는다.

# 공공 레시피(식품의약품안전처 API): 인증키가 있고 아직 한 번도 가져오지 않았으면, 서버를 켤 때 뒤에서(별도 스레드) 가져온다.
# 1,000개가 넘어 몇십 초 걸리므로 그동안에도 사이트는 바로 쓸 수 있게 한다. 직접 가져오려면 python import_public_recipes.py
# (python run.py 는 코드가 바뀌면 다시 켜지는 감시 프로세스가 하나 더 있어서, 실제 서버 프로세스에서만 실행한다)
if os.environ.get("FOODSAFETY_API_KEY") and (__name__ != "__main__" or os.environ.get("WERKZEUG_RUN_MAIN") == "true"):
    import threading

    from app.public_recipes import import_public_in_background
    threading.Thread(target=import_public_in_background, args=(app, os.environ["FOODSAFETY_API_KEY"]), daemon=True).start()

if __name__ == "__main__":
    app.run(debug=True)
