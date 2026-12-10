"""새 도메인(SITE_URL)으로 옮긴 뒤: 예전 onrender 주소·www 주소는 같은 페이지로 301 이동"""


def get(client, path, host, method="GET", **kw):
    return client.open(path, method=method, base_url=f"https://{host}", **kw)


def test_old_render_address_moves_to_new_domain(app, client):
    app.config["SITE_URL"] = "https://bumu.kr"
    r = get(client, "/recipes/12?from=mango", "recipe-mix-65dy.onrender.com")
    assert r.status_code == 301 and r.headers["Location"] == "https://bumu.kr/recipes/12?from=mango"
    r = get(client, "/", "www.bumu.kr")
    assert r.status_code == 301 and r.headers["Location"] == "https://bumu.kr/"
    assert get(client, "/sitemap.xml", "recipe-mix-65dy.onrender.com").headers["Location"] == "https://bumu.kr/sitemap.xml"


def test_new_domain_and_special_cases_not_redirected(app, client):
    app.config["SITE_URL"] = "https://bumu.kr"
    assert get(client, "/", "bumu.kr").status_code == 200
    assert get(client, "/healthz", "recipe-mix-65dy.onrender.com").status_code == 200   # 서버 깨우기는 그대로
    assert get(client, "/login", "recipe-mix-65dy.onrender.com", method="POST",
               data={"username": "x", "password": "y"}).status_code != 301               # 폼 제출은 옮기지 않음
    assert get(client, "/", "localhost").status_code == 200                               # 다른 주소(개발)는 그대로


def test_no_site_url_no_redirect(app, client):
    app.config["SITE_URL"] = ""
    assert get(client, "/", "recipe-mix-65dy.onrender.com").status_code == 200


def test_health_checkers_not_redirected_but_search_bots_are(app, client):
    app.config["SITE_URL"] = "https://bumu.kr"
    for ua in ("Render/1.0", "UptimeRobot/2.0", "cron-job.org", "kube-probe/1.27"):
        r = client.get("/", base_url="https://recipe-mix-65dy.onrender.com", headers={"User-Agent": ua})
        assert r.status_code == 200, ua  # 배포 상태 검사가 '/' 를 불러도 실패하지 않게
    r = client.get("/", base_url="https://recipe-mix-65dy.onrender.com",
                   headers={"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"})
    assert r.status_code == 301  # 검색 로봇은 새 주소로 (검색 정보를 옮기기 위해)


def test_contact_email_in_footer_only_when_set(app, client):
    assert "문의·제휴" not in client.get("/").get_data(as_text=True)
    app.config["CONTACT_EMAIL"] = "hello.bumu@example.com"
    html = client.get("/").get_data(as_text=True)
    assert '문의·제휴: <a href="mailto:hello.bumu@example.com">hello.bumu@example.com</a>' in html
