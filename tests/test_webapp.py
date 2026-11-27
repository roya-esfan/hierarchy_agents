"""Tests for the student web app, with random test agents (no API key, no cost):  python -m pytest"""
import importlib
import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HIERARCHY_TEST", "1")
    monkeypatch.setenv("TEST_DELAY", "0")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TEACHER_PASSWORD", "secret")
    import webapp.app
    app_module = importlib.reload(webapp.app)
    return TestClient(app_module.app)


def finish(client, game_id, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = client.get(f"/api/games/{game_id}").json()
        if status["status"] in ("done", "error"):
            return status
        time.sleep(0.05)
    raise AssertionError("the game did not finish")


def test_setup_shows_the_original_instructions(client):
    setup = client.get("/api/setup").json()
    assert "Your group consists of 7 persons" in setup["instruction"]
    assert setup["roles"] == ["A", "B", "C", "D", "E", "F", "G"]
    assert setup["questions"]


def test_preview_includes_the_additions_and_the_goal_choice(client):
    only_a = client.post("/api/preview", json={"goal": "A", "additions": "Share everything.", "role": "D"}).json()
    assert "ADDITIONAL INSTRUCTIONS\nShare everything." in only_a["prompt"]
    assert "4 cards of equal value" not in only_a["prompt"]
    everyone = client.post("/api/preview", json={"goal": "all", "additions": "", "role": "D"}).json()
    assert "4 cards of equal value" in everyone["prompt"]


def test_a_game_runs_from_start_to_result(client):
    game_id = client.post("/api/games", json={"name": "Group 1", "goal": "all", "additions": "Be quick."}).json()["id"]
    status = finish(client, game_id)
    assert status["status"] == "done", status.get("error")
    assert status["lines"] and status["outcome"] and status["analysis"]["patterns"]

    game = client.get(f"/api/games/{game_id}/game").json()
    assert game["runder"] and game["debrief"] and game["questions"]
    assert "perspektiv" not in game
    assert game["web"]["additions"] == "Be quick."

    log = client.get(f"/api/games/{game_id}/log")
    assert log.status_code == 200 and "Group-1" in log.headers["content-disposition"]
    assert log.json()["konfig"]["tilleggsinstruks"]["tekst"] == "Be quick."
    text = client.get(f"/api/games/{game_id}/text")
    assert "_full_game.txt" in text.headers["content-disposition"] and "Be quick." in text.text


def test_invalid_input_is_rejected(client):
    assert client.post("/api/games", json={"name": "   ", "goal": "A", "additions": ""}).status_code == 422
    assert client.post("/api/games", json={"name": "x", "goal": "B", "additions": ""}).status_code == 422
    assert client.post("/api/games", json={"name": "x", "goal": "A", "additions": "a" * 4001}).status_code == 422
    assert client.get("/api/games/nope").status_code == 404


def test_teacher_pages_need_the_password(client):
    assert client.get("/api/teacher/games").status_code == 401
    assert client.get("/api/teacher/games", headers={"X-Teacher-Password": "wrong"}).status_code == 401
    game_id = client.post("/api/games", json={"name": "Anna", "goal": "A", "additions": ""}).json()["id"]
    finish(client, game_id)
    games = client.get("/api/teacher/games", headers={"X-Teacher-Password": "secret"}).json()
    assert [g["name"] for g in games] == ["Anna"]
    archive = client.get("/api/teacher/zip", headers={"X-Teacher-Password": "secret"})
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert "overview.csv" in names and any(n.endswith("_Anna_" + game_id[:6] + ".json") for n in names)


def test_finished_games_survive_a_restart(client, tmp_path):
    game_id = client.post("/api/games", json={"name": "Ola", "goal": "A", "additions": ""}).json()["id"]
    finish(client, game_id)
    import webapp.app
    restarted = TestClient(importlib.reload(webapp.app).app)
    status = restarted.get(f"/api/games/{game_id}").json()
    assert status["status"] == "done" and status["analysis"]["patterns"]
    assert restarted.get(f"/api/games/{game_id}/game").status_code == 200
