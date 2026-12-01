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


def original(client):
    return client.get("/api/setup").json()["instruction"]


def test_preview_uses_the_students_instructions_and_only_a_knows_the_goal(client):
    text = original(client) + "\nShare everything."
    d = client.post("/api/preview", json={"instruction": text, "role": "D"}).json()["prompt"]
    assert "Share everything." in d and "You are D." in d and "HOW THE EXERCISE WORKS" in d
    assert "4 cards of equal value" not in d
    a = client.post("/api/preview", json={"instruction": text, "role": "A"}).json()["prompt"]
    assert "4 cards of equal value" in a


def test_deleting_everything_leaves_out_the_instructions_section(client):
    d = client.post("/api/preview", json={"instruction": "  ", "role": "D"}).json()["prompt"]
    assert "INSTRUCTIONS\n" not in d and "Your group consists" not in d
    assert "YOUR POSITION" in d and "HOW THE EXERCISE WORKS" in d
    a = client.post("/api/preview", json={"instruction": "", "role": "A"}).json()["prompt"]
    assert "INSTRUCTIONS\nThe task is accomplished" in a


def test_a_game_runs_from_start_to_result(client):
    text = "Everyone tells their leader which cards they have."
    game_id = client.post("/api/games", json={"name": "Group 1", "instruction": text}).json()["id"]
    status = finish(client, game_id)
    assert status["status"] == "done", status.get("error")
    assert status["lines"] and status["outcome"] and status["analysis"]["patterns"]
    assert status["changed"] is True

    game = client.get(f"/api/games/{game_id}/game").json()
    assert game["runder"] and game["debrief"] and game["questions"]
    assert "perspektiv" not in game
    assert game["web"]["instruction"] == text

    log = client.get(f"/api/games/{game_id}/log")
    assert log.status_code == 200 and "Group-1" in log.headers["content-disposition"]
    assert log.json()["konfig"]["instruks"] == text
    assert log.json()["konfig"]["maal_kjent_for"] == ["A"]
    text_file = client.get(f"/api/games/{game_id}/text")
    assert "_full_game.txt" in text_file.headers["content-disposition"] and text in text_file.text


def test_the_original_instructions_count_as_unchanged(client):
    reflowed = "  " + original(client).replace("\n", " \n ") + "\n"
    game_id = client.post("/api/games", json={"name": "Kari", "instruction": reflowed}).json()["id"]
    assert client.get(f"/api/games/{game_id}").json()["changed"] is False


def test_invalid_input_is_rejected(client):
    assert client.post("/api/games", json={"name": "   ", "instruction": "x"}).status_code == 422
    assert client.post("/api/games", json={"name": "x"}).status_code == 422
    assert client.post("/api/games", json={"name": "x", "instruction": "a" * 6001}).status_code == 422
    assert client.get("/api/games/nope").status_code == 404


def test_teacher_pages_need_the_password(client):
    assert client.get("/api/teacher/games").status_code == 401
    assert client.get("/api/teacher/games", headers={"X-Teacher-Password": "wrong"}).status_code == 401
    game_id = client.post("/api/games", json={"name": "Anna", "instruction": original(client)}).json()["id"]
    finish(client, game_id)
    games = client.get("/api/teacher/games", headers={"X-Teacher-Password": "secret"}).json()
    assert [g["name"] for g in games] == ["Anna"]
    archive = client.get("/api/teacher/zip", headers={"X-Teacher-Password": "secret"})
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert "overview.csv" in names and any(n.endswith("_Anna_" + game_id[:6] + ".json") for n in names)


def test_finished_games_survive_a_restart(client, tmp_path):
    game_id = client.post("/api/games", json={"name": "Ola", "instruction": original(client)}).json()["id"]
    finish(client, game_id)
    import webapp.app
    restarted = TestClient(importlib.reload(webapp.app).app)
    status = restarted.get(f"/api/games/{game_id}").json()
    assert status["status"] == "done" and status["analysis"]["patterns"]
    assert restarted.get(f"/api/games/{game_id}/game").status_code == 200


def test_the_live_status_lists_the_swaps_of_the_latest_round(client):
    game_id = client.post("/api/games", json={"name": "Per", "instruction": original(client)}).json()["id"]
    status = finish(client, game_id)
    assert isinstance(status["swaps"], list)
    assert all(len(pair) == 2 for pair in status["swaps"])
    assert set(status["received"]) == {r for pair in status["swaps"] for r in pair}


def test_interview_answers_are_asked_to_be_short():
    from agenter import debrief_prompt
    from motor import Spill
    from webapp.games import DEBRIEF_INSTRUCTION, SEED, condition, original_instruction
    cfg = condition(original_instruction())
    assert DEBRIEF_INSTRUCTION in debrief_prompt(Spill(cfg, SEED), "D")
