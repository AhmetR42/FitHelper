from fastapi.testclient import TestClient

from app.main import app
from app.models import Workout

from .conftest import TODAY

WORKOUT = {"date": "2026-10-13", "exercise": "Bench press", "sets": 4, "reps": 6, "weight_kg": 100}
PROFILE = {"name": "Sam", "age": 24, "sex": "male", "height_cm": 181}


def other_visitor() -> TestClient:
    """A second browser: same app and database, but its own cookies."""
    return TestClient(app)


def test_each_browser_gets_a_private_httponly_cookie(client):
    response = client.get("/api/health")
    cookie = response.headers["set-cookie"]
    assert "fithelper_workspace=" in cookie
    assert "HttpOnly" in cookie
    assert "samesite=lax" in cookie.lower()
    # The browser keeps the cookie, so a second request gets no new one.
    assert "set-cookie" not in client.get("/api/health").headers


def test_visitors_cannot_see_or_change_each_others_data(client):
    workout = client.post("/api/workouts", json=WORKOUT).json()
    weight = client.post("/api/weights", json={"date": "2026-10-13", "weight_kg": 80}).json()
    client.put("/api/profile", json=PROFILE)
    client.put("/api/exercises/plank/favorite", json={"favorite": True})

    stranger = other_visitor()
    assert stranger.get("/api/workouts").json() == []
    assert stranger.get("/api/weights").json() == []
    assert stranger.get("/api/profile").status_code == 404
    assert stranger.get("/api/workouts/exercises").json() == []
    assert stranger.get("/api/stats/exercise/Bench press").json() == []
    assert stranger.get("/api/stats/summary").json()["total_workouts"] == 0
    assert stranger.get("/api/exercises", params={"favorites": True}).json() == []

    assert stranger.put(f"/api/workouts/{workout['id']}", json=WORKOUT).status_code == 404
    assert stranger.delete(f"/api/workouts/{workout['id']}").status_code == 404
    assert stranger.delete(f"/api/weights/{weight['id']}").status_code == 404

    assert len(client.get("/api/workouts").json()) == 1
    assert client.get("/api/profile").json()["name"] == "Sam"


def test_demo_data_only_replaces_your_own_data(client):
    client.post("/api/workouts", json=WORKOUT)

    stranger = other_visitor()
    assert stranger.post("/api/demo").status_code == 201
    assert stranger.get("/api/stats/summary").json()["total_workouts"] > 10

    mine = client.get("/api/workouts").json()
    assert [w["weight_kg"] for w in mine] == [100]


def test_a_forged_cookie_just_gets_a_fresh_workspace(client):
    client.post("/api/workouts", json=WORKOUT)
    stranger = TestClient(app, cookies={"fithelper_workspace": "x' OR 1=1 --"})
    response = stranger.get("/api/workouts")
    assert response.json() == []
    assert "fithelper_workspace=" in response.headers["set-cookie"]


def test_owner_is_never_sent_to_the_browser(client):
    workout = client.post("/api/workouts", json=WORKOUT).json()
    assert "owner" not in workout
    assert all("owner" not in w for w in client.get("/api/weights").json())


def test_rows_without_owner_go_to_the_first_visitor(session):
    session.add(Workout(date=TODAY, exercise="Squat", sets=3, reps=5, weight_kg=100))
    session.commit()
    from app.database import get_session

    app.dependency_overrides[get_session] = lambda: session
    try:
        with TestClient(app) as first:
            assert [w["exercise"] for w in first.get("/api/workouts").json()] == ["Squat"]
            assert other_visitor().get("/api/workouts").json() == []
    finally:
        app.dependency_overrides.clear()


def test_security_headers(client):
    response = client.get("/")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    csp = response.headers["content-security-policy"]
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "<script>" not in response.text
