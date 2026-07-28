"""Phase 8: frontend smoke tests — pages render, cookie auth works, role gates
redirect, static assets serve. Full click-through is manual (the point of this
phase). Depends on admin_token so the institution + admin exist regardless of
run order (idempotent bootstrap)."""
from __future__ import annotations


def test_login_page_renders(client, admin_token):
    r = client.get("/web/login")
    assert r.status_code == 200
    assert "Log in" in r.text
    assert "access code" in r.text.lower()      # bootstrapped → join form shown


def test_root_redirects_to_web(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"] == "/web"


def test_index_redirects_to_login_when_anonymous(client):
    client.cookies.clear()
    r = client.get("/web", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/web/login"


def test_cookie_login_reaches_dashboard(client, admin_token):
    client.cookies.clear()
    r = client.post("/web/login",
                    data={"email": "admin@test.edu", "password": "admin-pass-1"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert client.cookies.get("access_token")            # HttpOnly cookie set
    dash = client.get("/web/teacher")
    assert dash.status_code == 200 and "Teacher dashboard" in dash.text
    client.cookies.clear()


def test_bad_login_shows_error(client):
    client.cookies.clear()
    r = client.post("/web/login",
                    data={"email": "admin@test.edu", "password": "wrong"})
    assert r.status_code == 401 and "Invalid credentials" in r.text


def test_protected_page_redirects_when_anonymous(client):
    client.cookies.clear()
    r = client.get("/web/teacher", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/web/login"


def test_cookie_auth_reaches_json_api(client, admin_token):
    """The same HttpOnly cookie authenticates the JSON API (same-origin fetch)."""
    client.cookies.clear()
    client.post("/web/login",
                data={"email": "admin@test.edu", "password": "admin-pass-1"})
    me = client.get("/auth/me")            # no Authorization header — cookie only
    assert me.status_code == 200 and me.json()["email"] == "admin@test.edu"
    client.cookies.clear()


def test_student_pages_render_for_a_learner(client, student_ctx):
    """Student UI pages render with the student's cookie."""
    client.cookies.clear()
    client.post("/web/login", data={"email": "student.query@test.edu",
                                    "password": "stud-query-1"})
    for path, needle in (("/web/student", "Learn"), ("/web/student/chat", "Chat"),
                         ("/web/student/lesson", "Lessons"),
                         ("/web/student/tests", "Tests"),
                         ("/web/student/profile", "profile")):
        r = client.get(path)
        assert r.status_code == 200, path
        assert needle.lower() in r.text.lower(), path
    client.cookies.clear()


def test_static_game_bundles_served(client):
    for game in ("bubble_shooter", "match_word", "fill_blanks"):
        r = client.get(f"/static/js/games/{game}.js")
        assert r.status_code == 200
        assert "window.Games" in r.text
