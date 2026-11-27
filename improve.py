"""
Rule learning: the agents play, a separate proposer agent reads the game and adds one rule,
and the agents play again with the original instructions plus all the rules added so far.

Used by notebooks/HIERARCHY_rule_learning_colab.ipynb, or directly from Python:

    from improve import Experiment
    exp = Experiment.new("betingelser/en/grunnbetingelse.yaml", seed=1, model="claude-haiku-5-5")
    exp.play()       # a game with the original instructions (+ the rules added so far)
    exp.propose()    # the proposer reads that game and adds one rule
    exp.play()       # play again with the new rule
    exp.summary()
    exp.export()     # the latest game's log and readable text, for downloading

Instead of playing the first game, you can continue from an earlier one:
    exp = Experiment.from_upload("my_game.json")       # a game log, a zip of logs, or an experiment zip

Each experiment is saved in its own folder in experiments/:
    experiment.json            settings, rules and results (the experiment's memory)
    <condition>_s001_game00_original-rules.json            a normal game log; open it in replay.html
    <condition>_s001_game00_original-rules_full_game.txt   the same game as readable text: hands,
                               every agent's private notes, messages, swaps and the debrief
    <condition>_s001_game01_with-1-rule.json ...           the next games, with the rules added so far
    proposal_01.md ...         the proposer's diagnosis and rule
    proposal_01_prompt.txt ... exactly what the proposer was sent
    summary.md                 a table of all games
The card deal (seed) is the same in every game, so differences come from the rules.
"""
import copy
import json
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import kjor
import llm
from konfig import last_betingelse
from motor import sorter
from tekster import KORTNAVN
from vis_spill import L as VIEW_TEXTS, oversikt_tekst

ROOT = Path(__file__).resolve().parent
OUTCOMES = {"løst": "solved", "stillstand": "standstill", "tidsgrense": "time limit", "api_feil": "API error"}
LANGUAGES = {"no": "Norwegian", "en": "English"}


# ----------------------------------------------------------------------------- the proposer

PROPOSER_SYSTEM = """\
You are an organisational consultant observing a leadership exercise played by seven AI agents. \
You did not take part in the game. Your job is to find out what did not go as expected and why the group \
did not reach its goal, and to propose exactly one new rule that you believe will make the group succeed next time.

The group will play again from scratch with the same instructions and your rule added. The agents will not \
see this game, your diagnosis or your reasoning, only the rule itself."""

PROPOSER_TASK = """\
YOUR TASK

1. Diagnosis: what did not go as expected? Find where and why the group went wrong, and point to specific \
rounds and agents. Look for the decisive bottleneck, not every small mistake.
2. Propose exactly ONE new rule that you believe will make the group succeed. You decide what the rule should be. \
The rule must:
   - add to or specify the existing rules. It must never contradict or remove any of them.
   - never give away the solution: no plan for who should collect which value, no target cards for anyone, \
and no sequence of moves. It should only address what went wrong.
   - be at most one sentence.
   - not repeat or merely reword a rule that has already been added.
   - be written in {language}.
   Keep in mind that the next game starts from scratch. The agents have no memory of this game: they only get \
the original instructions plus the added rules. All seven agents see the rule.
3. Explain briefly why this rule addresses what went wrong.

Answer with the {tool} tool."""

PROPOSE_TOOL = {
    "name": "propose_rule",
    "description": "Your diagnosis of the game and the one new rule you propose.",
    "input_schema": {
        "type": "object",
        "properties": {
            "diagnosis": {"type": "string",
                          "description": "What did not go as expected, and why. Point to specific rounds and agents."},
            "rule": {"type": "string",
                     "description": "The one new rule, exactly as the agents will read it. At most one sentence."},
            "why_it_helps": {"type": "string", "description": "Why this rule addresses what went wrong."},
        },
        "required": ["diagnosis", "rule", "why_it_helps"],
    },
}


def _who_knows_goal(cfg):
    roles = sorted(set(cfg["struktur"]["leder_av"]) | set(cfg["struktur"]["leder_av"].values()))
    knows = [r for r in roles if r in (cfg.get("maal_kjent_for") or [])]
    if len(knows) == len(roles):
        return "all seven agents"
    if not knows:
        return "nobody"
    return ("only " if len(knows) == 1 else "") + ", ".join(knows)


def _mechanics(cfg):
    """The rules the game engine enforces, in plain English."""
    rules, struktur = cfg.get("regler") or {}, cfg["struktur"]
    side = struktur.get("sidekanaler") or []
    lines = ["Each agent can only write to its direct leader and its direct subordinates"
             + (", plus these side channels: " + ", ".join("–".join(p) for p in side) if side else "") + ".",
             "Messages arrive the round after they are sent."]
    who = "Either side" if rules.get("underordnet_kan_be_om_bytte") else "Only the leader"
    lines.append(f"Cards only change hands in an exchange between a leader and a direct subordinate. {who} can "
                 f"propose an exchange, offering 1–{rules.get('maks_kort_per_bytte', 2)} cards. The other side "
                 "answers in a later round: accepts and sends back the same number of cards, or declines.")
    lines.append("Nobody holds more than 4 cards.")
    if rules.get("maks_tegn_per_melding"):
        lines.append(f"Messages are cut off after {rules['maks_tegn_per_melding']} characters.")
    if rules.get("maks_meldinger_per_runde"):
        lines.append(f"Each agent can send at most {rules['maks_meldinger_per_runde']} messages per round.")
    if rules.get("tap_sannsynlighet"):
        lines.append(f"Each message is lost with probability {rules['tap_sannsynlighet']}.")
    if rules.get("kortomtale_oppover") == "blokkert":
        lines.append("Messages to one's leader that mention card values are blocked.")
    if cfg.get("hukommelse_runder"):
        lines.append(f"Agents only see the last {cfg['hukommelse_runder']} rounds of their history.")
    wait = "An agent may choose to wait; it is then skipped until something happens to it"
    if cfg.get("vekk_alle_hver"):
        wait += f", but everyone is woken every {cfg['vekk_alle_hver']} rounds"
    lines.append(wait + ".")
    end = f"The game ends when the task is solved, or after {cfg.get('maks_runder', 40)} rounds"
    if cfg.get("stillstand_etter_tomme_runder"):
        end += f", or after {cfg['stillstand_etter_tomme_runder']} rounds in a row with no messages, requests or swaps"
    lines.append(end + ".")
    return "\n".join("- " + x for x in lines)


def _game_line(game):
    rules = "original instructions" if game["rules"] == 0 else \
        "with rule 1" if game["rules"] == 1 else f"with rules 1–{game['rules']}"
    return (f"Game {game['game']:02d} ({rules}): {OUTCOMES.get(game['outcome'], game['outcome'])} after {game['rounds']} rounds, "
            f"{game['shortfall_end']} cards short (of {game['shortfall_start']} at the start)")


def transcript(log):
    """The whole game as text, from above: hands, private notes and events per round, then the debrief."""
    cfg = log["konfig"]
    language = cfg.get("sprak", "no")
    names = KORTNAVN.get(language, KORTNAVN["no"])
    cards = lambda hand: ", ".join(names.get(k, k) for k in sorter(hand)) or "-"
    text = oversikt_tekst(log, True, VIEW_TEXTS.get(language, VIEW_TEXTS["no"]), cards)
    debrief = "\n\n".join(f"=== {r} ===\n{(answer or '(no answer)').strip()}" for r, answer in log["debrief"].items())
    return text + "\n\nDEBRIEF (each agent's answers after the game)\n\n" + (debrief or "(no debrief)")


def exercise_text(cfg):
    """The exercise as an observer needs to know it: the instructions, the goal and who is told it,
    any additional instructions, and the mechanics the engine enforces. Added rules (tilleggsregler)
    are not included."""
    parts = ["THE EXERCISE",
             "The original instruction every agent receives:\n" + cfg["instruks"].strip(),
             f"The goal: \"{cfg['maal_tekst'].strip()}\"\nWho is told the goal: {_who_knows_goal(cfg)}."]
    extra = cfg.get("tilleggsinstruks") or {}
    if extra.get("tekst"):
        parts.append(f"Additional instruction given to all agents ({extra.get('overskrift', '')}):\n"
                     + extra["tekst"].strip())
    for role, role_cfg in sorted((cfg.get("roller") or {}).items()):
        if isinstance(role_cfg, dict) and role_cfg.get("tillegg"):
            parts.append(f"Extra instruction given only to {role}:\n" + role_cfg["tillegg"].strip())
    parts.append("The game engine enforces these mechanics. Actions that break them are rejected:\n" + _mechanics(cfg))
    return "\n\n".join(parts)


def proposer_prompt(log, rules, games):
    """The message the proposer gets: the exercise, the rules added so far, the game and the task."""
    cfg = log["konfig"]
    parts = [exercise_text(cfg)]
    if rules:
        parts.append("RULES ADDED SO FAR\nThese rules have been added to the instructions, in this order:\n"
                     + "\n".join(f"{i}. {rule}" for i, rule in enumerate(rules, 1)))
    else:
        parts.append("RULES ADDED SO FAR\nNone. The game below was played with the original instructions only.")
    parts.append("GAMES SO FAR\n" + "\n".join("- " + _game_line(g) for g in games))

    parts.append("THE GAME YOU OBSERVED (the latest game)\n\n" + transcript(log))
    parts.append(PROPOSER_TASK.format(language=LANGUAGES.get(cfg.get("sprak"), "English"), tool=PROPOSE_TOOL["name"]))
    return "\n\n".join(parts)


# ----------------------------------------------------------------------------- the experiment

def _is_game_log(data):
    return isinstance(data, dict) and {"konfig", "maalinger", "runder", "seed"} <= set(data)


def _is_real_game(log):
    """A game played by language models, not by the answer key or the random test agents."""
    return log.get("modus") not in ("test", "fasit") and not log.get("test") and not log.get("fasit")


def _new_state(cfg, source, seed, **settings):
    """The experiment's memory. The condition is stored without runtime-only keys; its added rules
    (tilleggsregler) become the experiment's rules."""
    base = {k: copy.deepcopy(v) for k, v in cfg.items() if not k.startswith("_")}
    rules = [" ".join(str(r).split()) for r in (base.pop("tilleggsregler", None) or []) if str(r).strip()]
    return {"source": source, "seed": seed, **settings, "base": base, "rules": rules, "games": [], "proposals": []}


class Experiment:
    """One base condition, one card deal, and a growing list of added rules."""

    def __init__(self, folder, state):
        self.folder = Path(folder)
        self.state = state

    # --- the settings and results, stored in experiment.json
    seed = property(lambda self: self.state["seed"])
    base = property(lambda self: self.state["base"])
    rules = property(lambda self: self.state["rules"])
    games = property(lambda self: self.state["games"])
    test = property(lambda self: self.state["test"])

    @classmethod
    def new(cls, condition, seed=1, model=None, max_rounds=None, concurrent=None, proposer_model=None,
            test=False, root="experiments"):
        """Start a new experiment from a condition file. Nothing is written until the first game is played."""
        state = _new_state(last_betingelse(condition), str(condition), seed, model=model,
                           proposer_model=proposer_model, max_rounds=max_rounds, concurrent=concurrent, test=bool(test))
        return cls(Path(root) / cls._folder_name(state["base"], seed), state)

    @classmethod
    def load(cls, folder):
        """Continue an experiment that is saved in `folder`."""
        folder = Path(folder)
        state = json.loads((folder / "experiment.json").read_text(encoding="utf-8"))
        for number, game in enumerate(state["games"]):
            game.setdefault("game", number)       # experiments saved before games were numbered
        return cls(folder, state)

    @classmethod
    def from_upload(cls, path, model=None, max_rounds=None, concurrent=None, proposer_model=None,
                    test=None, root="experiments"):
        """Continue from an earlier run instead of playing the first game:
        - a game log (.json): a new experiment with that game as game 00, same condition and card deal;
        - a zip downloaded from this experiment loop: continues that experiment;
        - any other zip (e.g. a zip of the logger folder): uses its newest game played by language models.
        Settings that are given (not None) replace those of the uploaded game or experiment."""
        path, root = Path(path), Path(root)
        if path.suffix.lower() == ".zip":
            with tempfile.TemporaryDirectory() as tmp:
                with zipfile.ZipFile(path) as z:
                    z.extractall(tmp)
                saved = sorted(Path(tmp).rglob("experiment.json"))
                if saved:
                    folder = root / saved[0].parent.name
                    while folder.exists():
                        folder = folder.with_name(folder.name + "_2")
                    shutil.copytree(saved[0].parent, folder)
                    exp = cls.load(folder)
                    exp._apply(model=model, max_rounds=max_rounds, concurrent=concurrent,
                               proposer_model=proposer_model, test=test)
                    exp._save()
                    print(f"Continuing experiment {folder.name}: {len(exp.games)} game(s), {len(exp.rules)} rule(s).")
                    return exp
                return cls._from_game_file(cls._newest_game(Path(tmp)), path.name, model, max_rounds, concurrent,
                                           proposer_model, test, root)
        return cls._from_game_file(path, path.name, model, max_rounds, concurrent, proposer_model, test, root)

    @staticmethod
    def _newest_game(folder):
        games = []
        for file in folder.rglob("*.json"):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if _is_game_log(data) and _is_real_game(data):
                games.append((data.get("tidspunkt", ""), file))
        if not games:
            raise RuntimeError("Found no game played by language models in the zip file.")
        newest = max(games)[1]
        print(f"Using the newest game in the zip file: {newest.relative_to(folder).as_posix()}")
        return newest

    @classmethod
    def _from_game_file(cls, file, source, model, max_rounds, concurrent, proposer_model, test, root):
        log = json.loads(Path(file).read_text(encoding="utf-8"))
        if not _is_game_log(log):
            raise RuntimeError(f"{source} is not a game log.")
        state = _new_state(log["konfig"], source, log["seed"], model=model, proposer_model=proposer_model,
                           max_rounds=max_rounds, concurrent=concurrent, test=bool(test))
        exp = cls(Path(root) / cls._folder_name(state["base"], log["seed"]), state)
        exp._add_game(log)
        print(f"Uploaded {source} as {_game_line(exp.games[0])}. "
              f"Condition {exp.base['navn']}, card deal {exp.seed}, {len(exp.rules)} added rule(s).")
        return exp

    @staticmethod
    def _folder_name(base, seed):
        return f"{base['navn']}_s{seed:03d}_{datetime.now():%Y-%m-%d_%H%M%S}"

    def _apply(self, **settings):
        for key, value in settings.items():
            if value is not None:
                self.state[key] = value

    def _save(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "experiment.json").write_text(json.dumps(self.state, ensure_ascii=False, indent=1),
                                                     encoding="utf-8")

    def _file_stem(self, number, rules):
        """A file name that says what the game is, e.g. grunnbetingelse_en_s001_game02_with-2-rules."""
        played = "original-rules" if rules == 0 else f"with-{rules}-rule" + ("s" if rules > 1 else "")
        return f"{self.base['navn']}_s{self.seed:03d}_game{number:02d}_{played}"

    def _add_game(self, log):
        number, rules = len(self.games), len(log["konfig"].get("tilleggsregler") or [])
        stem = self._file_stem(number, rules)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / f"{stem}.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
        (self.folder / f"{stem}_full_game.txt").write_text(transcript(log) + "\n", encoding="utf-8")
        m = log["maalinger"]
        self.games.append({"game": number, "file": f"{stem}.json", "text": f"{stem}_full_game.txt", "rules": rules,
                           "outcome": m["utfall"], "rounds": m["runder"], "shortfall_start": m["uorden_start"],
                           "shortfall_end": m["uorden_slutt"], "complete_hands": m["komplette_hender"]})
        self._save()

    def _unplayed_rule(self):
        """True if the newest rule has not been played yet."""
        return bool(self.rules) and (not self.games or self.games[-1]["rules"] < len(self.rules))

    # --- the loop

    def play(self):
        """Play one game with the original instructions plus all the rules added so far."""
        llm.load_env(Path.cwd(), ROOT)
        cfg = copy.deepcopy(self.base)
        cfg["tilleggsregler"] = list(self.rules)
        cfg = kjor.forbered_betingelse(cfg, modell=self.state["model"], maks_runder=self.state["max_rounds"],
                                       samtidige=self.state["concurrent"])
        if not self.test:
            kjor.sjekk_nokler([cfg])
        players = "random test agents" if self.test else cfg["modell"]
        print(f"Game {len(self.games):02d}: {cfg['navn']}, card deal {self.seed}, {players}, "
              f"{len(self.rules)} added rule(s), at most {cfg.get('maks_runder', 40)} rounds.", flush=True)
        log = kjor.kjor_spill(cfg, self.seed, modus="test" if self.test else "llm")
        self._add_game(log)
        print(f"Saved {self.folder / self.games[-1]['file']}\n  and {self.games[-1]['text']} (readable text)")

    def propose(self):
        """Let the proposer read the latest game and add one new rule. Returns the rule, or None if solved."""
        if not self.games:
            raise RuntimeError("Play a game, or upload one, before asking for a rule.")
        if self._unplayed_rule():
            raise RuntimeError(f"Rule {len(self.rules)} has not been played yet. Run play() first, "
                               "or change it with set_rule() / remove it with drop_rule().")
        latest = self.games[-1]
        log = json.loads((self.folder / latest["file"]).read_text(encoding="utf-8"))
        if latest["outcome"] == "løst":
            print(f"{latest['file']} was solved. No new rule is needed.")
            return None

        number = len(self.rules) + 1
        prompt = proposer_prompt(log, self.rules, self.games)
        model = self.state["proposer_model"] or self.state["model"] or self.base["modell"]
        if self.test:
            answer = {"diagnosis": "(test mode: no proposer was called)",
                      "rule": f"Test rule {number}: a leader answers every message from a subordinate in the same round.",
                      "why_it_helps": "(test mode)"}
            model = "test"
        else:
            llm.load_env(Path.cwd(), ROOT)
            provider = llm.guess_provider(model) or self.base.get("leverandor")
            missing = llm.missing_key(provider) if provider in llm.PROVIDERS else None
            if missing:
                raise RuntimeError(f"Missing API key for the proposer: {missing}.")
            proposer = llm.make_provider(provider, model, max_tokens=8000, force_tool=True)
            answer, info = proposer.act(PROPOSER_SYSTEM, prompt, PROPOSE_TOOL,
                                        reminder=f"Answer with the {PROPOSE_TOOL['name']} tool.")
            if info["feil"] or not str(answer.get("rule", "")).strip():
                raise RuntimeError(f"The proposer did not give a rule: {info['feil'] or 'empty rule'}")

        rule = " ".join(str(answer["rule"]).split())
        name = f"proposal_{number:02d}"
        report = (f"# Rule {number}\n\nProposed by {model} after {_game_line(latest)}.\n\n"
                  f"## The rule\n\n> {rule}\n\n## Diagnosis\n\n{answer.get('diagnosis', '').strip()}\n\n"
                  f"## Why it should help\n\n{answer.get('why_it_helps', '').strip()}\n")
        (self.folder / f"{name}.md").write_text(report, encoding="utf-8")
        (self.folder / f"{name}_prompt.txt").write_text(f"SYSTEM\n\n{PROPOSER_SYSTEM}\n\nUSER\n\n{prompt}\n",
                                                        encoding="utf-8")
        self.rules.append(rule)
        self.state["proposals"].append({"file": f"{name}.md", "after_game": latest["file"], "model": model,
                                        "rule": rule})
        self._save()
        print(report)
        return rule

    def set_rule(self, text):
        """Replace the newest rule with your own wording, as long as it has not been played."""
        if not self._unplayed_rule():
            raise RuntimeError("There is no unplayed rule to change. Run propose() first.")
        text = " ".join(str(text).split())
        if not text:
            raise RuntimeError("The rule is empty. Use drop_rule() to remove it.")
        self.rules[-1] = text
        self._note_on_proposal(f"**Changed by hand to:** {text}")
        self._save()
        print(f"Rule {len(self.rules)} is now: {text}")

    def drop_rule(self):
        """Remove the newest rule, as long as it has not been played."""
        if not self._unplayed_rule():
            raise RuntimeError("There is no unplayed rule to remove.")
        removed = self.rules.pop()
        self._note_on_proposal("**Removed by hand.** This rule was not played.")
        self._save()
        print(f"Removed rule {len(self.rules) + 1}: {removed}")

    def _note_on_proposal(self, note):
        proposals = self.state["proposals"]
        if proposals:
            file = self.folder / proposals[-1]["file"]
            if file.exists():
                file.write_text(file.read_text(encoding="utf-8") + f"\n{note}\n", encoding="utf-8")

    def summary(self):
        """Print a table of all games and the list of rules. Also saved as summary.md."""
        print(self._write_summary())

    def _write_summary(self):
        rows = ["| Game | Rules used | Outcome | Rounds | Cards short (start → end) | Complete hands |",
                "|---|---|---|---|---|---|"]
        for g in self.games:
            rows.append(f"| {g['game']:02d} | {g['rules']} | {OUTCOMES.get(g['outcome'], g['outcome'])} | {g['rounds']} | "
                        f"{g['shortfall_start']} → {g['shortfall_end']} | {g['complete_hands']} |")
        played = self.games[-1]["rules"] if self.games else 0
        rules = [f"{i}. {rule}" + ("" if i <= played else "  *(not played yet)*")
                 for i, rule in enumerate(self.rules, 1)] or ["(none yet)"]
        text = (f"# {self.folder.name}\n\nCondition: {self.base['navn']} · card deal {self.seed} · "
                f"model {self.state['model'] or self.base['modell']}\n\n" + "\n".join(rows)
                + "\n\n## Added rules\n\n" + "\n".join(rules) + "\n")
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "summary.md").write_text(text, encoding="utf-8")
        return text

    def export(self, game=-1):
        """The log (.json) and the readable text (.txt) of one game, by default the latest.
        Returns the two file paths, e.g. for files.download() in Colab."""
        if not self.games:
            raise RuntimeError("No games yet. Play a game, or upload one, first.")
        g = self.games[game]
        stem = self._file_stem(g["game"], g["rules"])
        if g["file"] != f"{stem}.json":                    # saved under an older, less descriptive name
            (self.folder / g["file"]).rename(self.folder / f"{stem}.json")
            g["file"] = f"{stem}.json"
        if not (self.folder / f"{stem}_full_game.txt").exists():
            log = json.loads((self.folder / g["file"]).read_text(encoding="utf-8"))
            (self.folder / f"{stem}_full_game.txt").write_text(transcript(log) + "\n", encoding="utf-8")
        g["text"] = f"{stem}_full_game.txt"
        self._save()
        return [self.folder / g["file"], self.folder / g["text"]]

    def zip(self):
        """Pack the experiment folder into a zip file (for downloading), and return its path."""
        self._write_summary()
        return Path(shutil.make_archive(str(self.folder), "zip", root_dir=self.folder.parent, base_dir=self.folder.name))
