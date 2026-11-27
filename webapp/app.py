"""
The student web app: students change the instructions of HIERARCHY as they like, run one game with the teacher's
API key, watch it live and read an analysis afterwards. The teacher sees all games at /teacher.

Run locally (from the repository root):
    pip install -r requirements.txt -r webapp/requirements.txt
    HIERARCHY_TEST=1 TEACHER_PASSWORD=test uvicorn webapp.app:app --reload     # free: random test agents
    uvicorn webapp.app:app                                                      # real games (ANTHROPIC_API_KEY in .env)
Then open http://127.0.0.1:8000

Settings (environment variables; on Render: the service's Environment page):
    ANTHROPIC_API_KEY   the key the games run on
    TEACHER_PASSWORD    password for /teacher (the teacher page is off until it is set)
    MODEL               the agents' model, default gpt-6-luna (OpenAI; needs OPENAI_API_KEY)
    OPENAI_API_KEY      if set, the analysis is written by an OpenAI model
    ANALYSIS_MODEL      the analysis agent's model: default gpt-6.2-sol with OPENAI_API_KEY, else claude-sonnet-5-5
    MAX_GAMES           games that run at the same time, default 40; the rest wait in a queue
    CALLS_PER_GAME      simultaneous API calls per game, default 3
    DATA_DIR            where finished games are saved, default webapp_data
    HIERARCHY_TEST      1 = random test agents and a placeholder analysis (no API key, no cost)
"""
import os
import secrets
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

import llm
from agenter import systemprompt
from motor import Spill
from tekster import KORTNAVN

from .games import SEED, GameManager, base_condition, condition, roles

STATIC = Path(__file__).resolve().parent / "static"
MAX_INSTRUCTION = 6000

llm.load_env(Path.cwd(), Path(__file__).resolve().parents[1])
TEST = os.environ.get("HIERARCHY_TEST") == "1"
MODEL = os.environ.get("MODEL", "gpt-6-luna")
ANALYSIS_MODEL = os.environ.get("ANALYSIS_MODEL") or (
    "gpt-6.2-sol" if os.environ.get("OPENAI_API_KEY") else "claude-sonnet-5-5")
manager = GameManager(
    os.environ.get("DATA_DIR", "webapp_data"),
    max_games=int(os.environ.get("MAX_GAMES", 40)),
    calls_per_game=int(os.environ.get("CALLS_PER_GAME", 3)),
    model=MODEL, analysis_model=ANALYSIS_MODEL, test=TEST, test_delay=float(os.environ.get("TEST_DELAY", 0.4 if TEST else 0)),
)

app = FastAPI(title="HIERARCHY with AI agents", docs_url=None, redoc_url=None)


class Setup(BaseModel):
    instruction: str = Field(max_length=MAX_INSTRUCTION)


class NewGame(Setup):
    name: str = Field(min_length=1, max_length=60)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value):
        if not value.strip():
            raise ValueError("Write your name or your group's name.")
        return value.strip()


class Preview(Setup):
    role: Literal["A", "B", "C", "D", "E", "F", "G"] = "D"


def find(game_id):
    game = manager.get(game_id)
    if not game:
        raise HTTPException(404, "No game with this id. Games are kept until the server restarts.")
    return game


def check_teacher(password):
    expected = os.environ.get("TEACHER_PASSWORD")
    if not expected:
        raise HTTPException(503, "The teacher page is off. Set TEACHER_PASSWORD on the server.")
    if not password or not secrets.compare_digest(password.encode(), expected.encode()):
        raise HTTPException(401, "Wrong password.")


# ----------------------------------------------------------------------------- students

@app.get("/api/setup")
def setup():
    cfg = base_condition()
    return {"instruction": cfg["instruks"].strip(), "goal_text": cfg["maal_tekst"].strip(), "roles": roles(cfg),
            "leaders": cfg["struktur"]["leder_av"], "questions": cfg["debrief"]["sporsmal"],
            "max_rounds": cfg["maks_runder"], "max_instruction": MAX_INSTRUCTION, "model": MODEL, "test": TEST,
            "cards": KORTNAVN["en"]}


@app.post("/api/preview")
def preview(body: Preview):
    """The full system prompt one agent would get with these settings."""
    cfg = condition(body.instruction)
    return {"role": body.role, "prompt": systemprompt(Spill(cfg, SEED), body.role)}


@app.post("/api/games")
def new_game(body: NewGame):
    return {"id": manager.start(body.name, body.instruction).id}


@app.get("/api/games/{game_id}")
def game_status(game_id: str):
    return manager.status(find(game_id))


@app.get("/api/games/{game_id}/game")
def game_details(game_id: str):
    """The finished game for the result view, without the large per-agent prompt history."""
    log = manager.log(find(game_id))
    if not log:
        raise HTTPException(409, "The game is not finished yet.")
    keep = ("betingelse", "seed", "maalinger", "start_hender", "slutt_hender", "runder", "debrief", "web")
    return {k: log[k] for k in keep if k in log} | {"questions": log["konfig"]["debrief"]["sporsmal"]}


@app.get("/api/games/{game_id}/log")
def download_log(game_id: str):
    game = find(game_id)
    if not manager.log(game):
        raise HTTPException(409, "The game is not finished yet.")
    return FileResponse(manager.data_dir / f"{game.id}.json", media_type="application/json",
                        filename=f"{game.file_stem()}.json")


@app.get("/api/games/{game_id}/text")
def download_text(game_id: str):
    game = find(game_id)
    if not manager.log(game):
        raise HTTPException(409, "The game is not finished yet.")
    return PlainTextResponse(manager.text(game), headers={
        "Content-Disposition": f'attachment; filename="{game.file_stem()}_full_game.txt"'})


# ----------------------------------------------------------------------------- teacher

@app.get("/api/teacher/games")
def teacher_games(x_teacher_password: str | None = Header(None)):
    check_teacher(x_teacher_password)
    return [game.meta() for game in manager.all_games()]


@app.get("/api/teacher/zip")
def teacher_zip(x_teacher_password: str | None = Header(None)):
    check_teacher(x_teacher_password)
    return Response(manager.zip_all(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="hierarchy_class_games.zip"'})


@app.get("/teacher")
def teacher_page():
    return FileResponse(STATIC / "teacher.html")


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
