"""Tests for added rules (tilleggsregler) and the rule-learning loop in improve.py.
Everything runs with random test agents, so no API key is needed:  python -m pytest"""
import copy
import json
from pathlib import Path

from agenter import systemprompt
from konfig import last_betingelse
from motor import Spill

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "demo_patched_procedure_seed1.json"


def test_system_prompt_unchanged_without_added_rules():
    log = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    spill = Spill(log["konfig"], log["seed"])
    for role, prompt in log["systemprompter"].items():
        assert systemprompt(spill, role) == prompt


def test_added_rules_are_shown_to_every_agent():
    cfg = last_betingelse(ROOT / "betingelser" / "en" / "grunnbetingelse.yaml")
    cfg["tilleggsregler"] = ["Rule one.", "Rule two."]
    spill = Spill(cfg, 1)
    for role in spill.roller:
        assert "ADDITIONAL RULES\n1. Rule one.\n2. Rule two." in systemprompt(spill, role)


# ---------------------------------------------------------------- the rule-learning loop

import zipfile

import pytest

from improve import Experiment, proposer_prompt

CONDITION = ROOT / "betingelser" / "en" / "grunnbetingelse.yaml"


def new_experiment(tmp_path):
    return Experiment.new(CONDITION, seed=1, max_rounds=4, test=True, root=tmp_path)


def test_loop_play_propose_play(tmp_path):
    exp = new_experiment(tmp_path)
    exp.play()
    exp.propose()
    exp.play()
    exp.summary()

    folder = exp.folder
    for name in ("experiment.json", "grunnbetingelse_en_s001_game00_original-rules.json",
                 "grunnbetingelse_en_s001_game00_original-rules_full_game.txt", "proposal_01.md",
                 "proposal_01_prompt.txt", "grunnbetingelse_en_s001_game01_with-1-rule.json",
                 "grunnbetingelse_en_s001_game01_with-1-rule_full_game.txt", "summary.md"):
        assert (folder / name).exists(), name
    assert len(exp.rules) == 1
    first = json.loads((folder / exp.games[0]["file"]).read_text(encoding="utf-8"))
    second = json.loads((folder / exp.games[1]["file"]).read_text(encoding="utf-8"))
    assert first["konfig"]["tilleggsregler"] == []
    assert second["konfig"]["tilleggsregler"] == exp.rules
    assert first["seed"] == second["seed"] == 1
    assert exp.rules[0] in (folder / "summary.md").read_text(encoding="utf-8")


def test_one_rule_per_game(tmp_path):
    exp = new_experiment(tmp_path)
    with pytest.raises(RuntimeError):
        exp.propose()                      # nothing played yet
    exp.play()
    exp.propose()
    with pytest.raises(RuntimeError):
        exp.propose()                      # rule 1 has not been played yet
    exp.set_rule("  A leader answers   every message from a subordinate in the same round. ")
    assert exp.rules == ["A leader answers every message from a subordinate in the same round."]
    exp.play()
    with pytest.raises(RuntimeError):
        exp.set_rule("Too late, rule 1 has been played.")


def test_drop_rule(tmp_path):
    exp = new_experiment(tmp_path)
    exp.play()
    exp.propose()
    exp.drop_rule()
    assert exp.rules == []
    exp.propose()                          # allowed again: the newest game used all rules
    assert len(exp.rules) == 1


def test_resume_from_folder(tmp_path):
    exp = new_experiment(tmp_path)
    exp.play()
    exp.propose()
    again = Experiment.load(exp.folder)
    assert again.rules == exp.rules and again.games == exp.games
    again.play()
    assert len(again.games) == 2


def test_upload_a_game_log(tmp_path):
    exp = Experiment.from_upload(EXAMPLE, test=True, max_rounds=4, root=tmp_path)
    log = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert exp.seed == log["seed"]
    assert exp.base["navn"] == log["konfig"]["navn"]
    assert exp.games[0]["file"] == "prosedyre_lappet_en_s001_game00_original-rules.json"
    assert exp.games[0]["rounds"] == log["maalinger"]["runder"]
    exp.propose()
    exp.play()
    assert len(exp.games) == 2


def test_upload_a_zip_of_logs_skips_answer_key_games(tmp_path):
    archive = tmp_path / "logs.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.write(EXAMPLE, "prosedyre_lappet_en/spill_s001.json")
        z.write(ROOT / "examples" / "answer_key_seed1.json", "FASIT-alle_kjenner_maalet_en/spill_s001.json")
    exp = Experiment.from_upload(archive, test=True, root=tmp_path / "experiments")
    assert exp.base["navn"] == json.loads(EXAMPLE.read_text(encoding="utf-8"))["konfig"]["navn"]


def test_download_and_upload_an_experiment(tmp_path):
    exp = new_experiment(tmp_path / "session1")
    exp.play()
    exp.propose()
    archive = exp.zip()
    again = Experiment.from_upload(archive, root=tmp_path / "session2")
    assert again.rules == exp.rules and again.games == exp.games
    again.play()
    assert (again.folder / "grunnbetingelse_en_s001_game01_with-1-rule.json").exists()


def test_export_the_latest_game(tmp_path):
    exp = new_experiment(tmp_path)
    exp.play()
    exp.propose()
    exp.play()
    log_file, text_file = exp.export()
    assert log_file.name == "grunnbetingelse_en_s001_game01_with-1-rule.json"
    assert text_file.name == "grunnbetingelse_en_s001_game01_with-1-rule_full_game.txt"
    text = text_file.read_text(encoding="utf-8")
    assert "[A thinks]" in text and "DEBRIEF" in text
    assert exp.export(0)[0].name == "grunnbetingelse_en_s001_game00_original-rules.json"


def test_export_renames_games_saved_under_the_old_names(tmp_path):
    exp = new_experiment(tmp_path)
    exp.play()
    old = exp.folder / "game_00.json"                       # how games were named before
    (exp.folder / exp.games[0]["file"]).rename(old)
    (exp.folder / exp.games[0]["text"]).unlink()
    exp.games[0]["file"] = old.name
    del exp.games[0]["text"], exp.games[0]["game"]
    exp._save()
    exp = Experiment.load(exp.folder)
    log_file, text_file = exp.export()
    assert log_file.name == "grunnbetingelse_en_s001_game00_original-rules.json" and log_file.exists()
    assert text_file.exists() and not old.exists()


def test_proposer_prompt():
    log = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    games = [{"game": 0, "file": "game_00.json", "rules": 0, "outcome": "tidsgrense", "rounds": 60,
              "shortfall_start": 16, "shortfall_end": 4, "complete_hands": 4}]
    prompt = proposer_prompt(log, [], games)
    assert log["konfig"]["instruks"].strip() in prompt
    assert log["konfig"]["tilleggsinstruks"]["tekst"].strip() in prompt
    assert "all seven agents" in prompt
    assert "never give away the solution" in prompt
    assert "never contradict or remove" in prompt
    assert log["debrief"]["A"].strip()[:200] in prompt
    assert "[A thinks]" in prompt                          # the agents' private notes
    assert "same card" not in prompt.lower()                # the proposer is not told the deal repeats
