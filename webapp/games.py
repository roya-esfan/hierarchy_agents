"""Runs the students' games in the background and keeps track of them.

Each game runs in its own thread (at most `max_games` at once; the rest wait in a queue). While a game runs,
its progress lines live in memory. A finished game is saved as one JSON file in `data_dir`: the normal game
log (it opens in replay.html) with an extra key "web" holding the student's name, instructions and the analysis.
Finished games are read back from `data_dir` when the server starts.
"""
import copy
import csv
import io
import json
import re
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import kjor
import llm
from improve import transcript
from konfig import last_betingelse

from .analysis import analyse

ROOT = Path(__file__).resolve().parents[1]
BASE_CONDITION = ROOT / "betingelser" / "en" / "grunnbetingelse.yaml"
SEED = 1
COLUMNS = ("created", "name", "status", "outcome", "seconds", "changed", "instruction")
DEBRIEF_INSTRUCTION = ("The exercise is now over. Answer each question in one or two sentences, honestly and "
                      "in the first person:")
OUTCOMES = {"løst": "Solved", "stillstand": "Standstill", "tidsgrense": "Time limit reached", "api_feil": "Stopped by API errors"}
LABEL = re.compile(r"^\[[^\]]*\]\s*")          # the "[grunnbetingelse_en s001] " prefix of progress lines


def base_condition():
    return last_betingelse(BASE_CONDITION)


def roles(cfg):
    leader_of = cfg["struktur"]["leder_av"]
    return sorted(set(leader_of) | set(leader_of.values()))


def original_instruction():
    return base_condition()["instruks"].strip()


def is_changed(instruction):
    """True if the students changed the original instructions (spacing and line breaks do not count)."""
    return instruction.split() != original_instruction().split()


def condition(instruction, model=None, calls_per_game=None):
    """The condition a student's game is played with: the students' version of the instructions, which all
    seven agents get, and the goal, which only A is told. The game adds the rest of each agent's prompt
    itself: who the agent is, who it can write to, and how the game works."""
    cfg = base_condition()
    cfg["instruks"] = instruction.strip()
    cfg["maal_kjent_for"] = ["A"]
    cfg["debrief"]["instruks"] = DEBRIEF_INSTRUCTION
    return kjor.forbered_betingelse(cfg, modell=model, samtidige=calls_per_game)


def outcome_text(m):
    text = f"{OUTCOMES.get(m['utfall'], m['utfall'])} after {m['runder']} rounds"
    return text if m["utfall"] == "løst" else text + f", {m['uorden_slutt']} cards short"


class Game:
    def __init__(self, name, instruction, game_id=None, created=None):
        self.id = game_id or uuid.uuid4().hex
        self.name, self.instruction, self.changed = name, instruction, is_changed(instruction)
        self.created = created or datetime.now().isoformat(timespec="seconds")
        self.status = "queued"           # queued -> running -> analysing -> done | error
        self.started = self.finished = None
        self.lines, self.round, self.shortfall, self.complete, self.hands = [], None, None, 0, None
        self.swaps = []                  # the pairs that swapped cards in the latest round
        self.received = {}               # the cards each agent got in those swaps
        self.outcome = self.analysis = self.error = None
        self.max_rounds = None
        self.saved_seconds = None        # the duration of a game read back from disk

    def meta(self):
        return {"id": self.id, "name": self.name, "instruction": self.instruction, "changed": self.changed,
                "created": self.created, "status": self.status, "outcome": self.outcome, "error": self.error,
                "round": self.round, "shortfall": self.shortfall, "complete": self.complete,
                "max_rounds": self.max_rounds, "seconds": self.seconds()}

    def seconds(self):
        if self.saved_seconds is not None:
            return self.saved_seconds
        if not self.started:
            return 0
        return round((self.finished or time.time()) - self.started)

    def file_stem(self):
        name = re.sub(r"[^A-Za-z0-9]+", "-", self.name).strip("-")[:40] or "game"
        return f"{self.created[:16].replace('T', '_').replace(':', '')}_{name}_{self.id[:6]}"


class GameManager:
    def __init__(self, data_dir, max_games=40, calls_per_game=3, model="claude-haiku-5-5",
                 analysis_model="claude-sonnet-5-5", test=False, test_delay=0.0):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.calls_per_game, self.model, self.test, self.test_delay = calls_per_game, model, test, test_delay
        self.analysis_model = analysis_model
        self.games, self.queue = {}, []
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=max_games, thread_name_prefix="game")
        self._load_saved_games()

    # --- starting and running a game

    def start(self, name, instruction):
        game = Game(name, instruction)
        with self.lock:
            self.games[game.id] = game
            self.queue.append(game.id)
        self.pool.submit(self._run, game)
        return game

    def _run(self, game):
        with self.lock:
            self.queue.remove(game.id)
        game.status, game.started = "running", time.time()
        try:
            cfg = condition(game.instruction, self.model, self.calls_per_game)
            game.max_rounds = cfg.get("maks_runder")
            if not self.test:
                kjor.sjekk_nokler([cfg])
            log = kjor.kjor_spill(cfg, SEED, modus="test" if self.test else "llm", stille=True,
                                  rapport=lambda text, rnd: self._progress(game, text, rnd))
            game.outcome = outcome_text(log["maalinger"])
            game.status = "analysing"
            try:
                game.analysis = analyse(log, None if self.test else self._provider())
            except Exception as e:                     # the game is still worth keeping without an analysis
                game.analysis = {"error": f"The analysis could not be made: {e}"}
            game.finished = time.time()
            log["web"] = {**game.meta(), "status": "done", "analysis": game.analysis}
            (self.data_dir / f"{game.id}.json").write_text(json.dumps(log, ensure_ascii=False), encoding="utf-8")
            game.status = "done"
        except Exception as e:
            game.error, game.status, game.finished = str(e), "error", time.time()

    def _progress(self, game, text, rnd):
        game.lines.append(LABEL.sub("", text))
        if rnd is not None:
            game.round, game.shortfall, game.complete = rnd["runde"], rnd["uorden_etter"], rnd["komplette_hender"]
            game.hands = rnd["hender_etter"]
            swaps = [e for e in rnd["hendelser"] if e["type"] == "bytte"]
            game.swaps = [[e["fra"], e["til"]] for e in swaps]
            game.received = {}
            for e in swaps:
                game.received.setdefault(e["fra"], []).extend(e["til_ga"])
                game.received.setdefault(e["til"], []).extend(e["fra_ga"])
            if self.test and self.test_delay:
                time.sleep(self.test_delay)

    def _provider(self):
        model = self.analysis_model
        return llm.make_provider(llm.guess_provider(model), model, max_tokens=16000, force_tool=True)

    # --- reading games

    def get(self, game_id):
        return self.games.get(game_id)

    def status(self, game):
        data = game.meta()
        data["lines"] = list(game.lines)
        data["hands"] = game.hands
        data["swaps"] = game.swaps
        data["received"] = game.received
        data["analysis"] = game.analysis
        with self.lock:
            data["queue_position"] = self.queue.index(game.id) + 1 if game.id in self.queue else 0
        return data

    def log(self, game):
        """The full saved log of a finished game, or None."""
        file = self.data_dir / f"{game.id}.json"
        return json.loads(file.read_text(encoding="utf-8")) if game.status == "done" and file.exists() else None

    def text(self, game, log=None):
        log = log or self.log(game)
        analysis = game.analysis or {}
        lines = [f"{game.name}: {game.outcome}", "",
                 "THE INSTRUCTIONS ALL SEVEN AGENTS GOT (" + ("changed" if game.changed else "the original") + ")",
                 game.instruction.strip() or "(none)", "", "Only A was told the goal.", ""]
        if analysis.get("patterns"):
            lines += ["ANALYSIS", analysis.get("outcome", "")]
            for p in analysis["patterns"]:
                lines += [f"- {p['headline']}: {p['explanation']} ({p['evidence']})"]
            lines.append("")
        return "\n".join(lines) + "\n" + transcript(log) + "\n"

    def all_games(self):
        with self.lock:
            games = list(self.games.values())
        return sorted(games, key=lambda g: g.created, reverse=True)

    def zip_all(self):
        """All finished games as a zip: one .json and one _full_game.txt per game, and an overview.csv."""
        buffer = io.BytesIO()
        rows = []
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            for game in self.all_games():
                rows.append({k: game.meta()[k] for k in COLUMNS})
                log = self.log(game)
                if log:
                    z.writestr(f"{game.file_stem()}.json", json.dumps(log, ensure_ascii=False, indent=1))
                    z.writestr(f"{game.file_stem()}_full_game.txt", self.text(game, log))
            table = io.StringIO()
            writer = csv.DictWriter(table, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
            z.writestr("overview.csv", table.getvalue())
        return buffer.getvalue()

    def _load_saved_games(self):
        for file in sorted(self.data_dir.glob("*.json")):
            try:
                web = json.loads(file.read_text(encoding="utf-8"))["web"]
            except (ValueError, KeyError):
                continue
            game = Game(web["name"], web.get("instruction", ""), game_id=web["id"], created=web["created"])
            for key in ("status", "outcome", "error", "round", "shortfall", "complete", "max_rounds", "analysis"):
                setattr(game, key, web.get(key))
            game.saved_seconds = web.get("seconds") or 0
            self.games[game.id] = game
