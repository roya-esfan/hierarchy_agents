// The student page: write the instructions, run the game, follow it live, read the result.
"use strict";

const LAST_GAME = "hierarchy.lastGame";
const DRAFT = "hierarchy.draft";
const stored = (key) => ({
  get() { try { return JSON.parse(localStorage.getItem(key)); } catch (_) { return null; } },
  set(value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) { /* storage blocked */ } },
});
const remember = stored(LAST_GAME);
const draft = stored(DRAFT);          // the student's own version of the instructions, kept between visits

let setup = null;
let watching = null;   // the game id the page is following
let liveChart = null;
let clock = { seconds: 0, at: 0, running: false };
let lastRound = null;  // the round whose swaps the chart has shown

// ---------------------------------------------------------------- start-up and navigation

async function start() {
  orgChart($("intro-chart"));
  try {
    setup = await getJSON("/api/setup");
  } catch (e) {
    document.querySelector(".page").insertAdjacentHTML("beforeend",
      `<p class="error">The game server is not answering (${esc(e.message)}). Reload the page in a minute.</p>`);
    return;
  }
  $("goal-text").textContent = `“${setup.goal_text}”`;
  const own = draft.get();
  $("instruction").value = typeof own === "string" ? own : setup.instruction;
  if (isChanged()) say("Your saved version from last time.");
  fitText();
  $("preview-role").innerHTML = setup.roles.map((r) => `<option${r === "D" ? " selected" : ""}>${r}</option>`).join("");
  route();
}

function route() {
  const id = new URLSearchParams(location.search).get("game");
  if (id) showGame(id); else showForm();
}

function go(url) {
  history.pushState(null, "", url);
  route();
}

window.addEventListener("popstate", route);

// ---------------------------------------------------------------- 1. writing the instructions

function showForm() {
  watching = null;
  $("view-game").hidden = true;
  $("view-form").hidden = false;
  fitText();                      // the box can only measure its text while it is visible
  const last = remember.get();
  $("last-game").hidden = !last;
  if (last) {
    const link = $("last-game").querySelector("a");
    link.textContent = `Back to your game, “${last.name}”`;
    link.onclick = (e) => { e.preventDefault(); go(`?game=${encodeURIComponent(last.id)}`); };
  }
}

function settings() {
  return { instruction: $("instruction").value };
}

const words = (text) => text.trim().split(/\s+/).join(" ");
const isChanged = () => words($("instruction").value) !== words(setup.instruction);

function fitText() {
  const box = $("instruction");
  box.style.height = "auto";
  box.style.height = `${box.scrollHeight + 4}px`;
  $("count").textContent = box.value.length.toLocaleString("en");
}

function say(text) {
  $("saved").textContent = text;
  $("saved").hidden = !text;
}

function setEditing(on) {
  $("instruction").readOnly = !on;
  $("edit").hidden = on;
  $("edit-tools").hidden = !on;
  document.querySelectorAll(".save").forEach((b) => { b.hidden = !on; });
}

function startEditing() {
  setEditing(true);
  say("");
  $("instruction").focus();
}

function save() {
  setEditing(false);
  draft.set(isChanged() ? $("instruction").value : null);
  say(isChanged() ? "Saved. All seven agents will get your version." : "Saved. The agents will get the original instructions.");
  fitText();
  schedulePreview();
}

$("edit").addEventListener("click", startEditing);
document.querySelectorAll(".save").forEach((b) => b.addEventListener("click", save));

$("reset").addEventListener("click", () => {
  if (isChanged() && !confirm("Replace your text with the original instructions?")) return;
  $("instruction").value = setup.instruction;
  draft.set(null);
  fitText();
  schedulePreview();
});

let previewTimer = null;
async function refreshPreview() {
  if (!$("preview").open) return;
  try {
    const body = { ...settings(), role: $("preview-role").value };
    const answer = await getJSON("/api/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    $("preview-text").textContent = answer.prompt;
  } catch (e) {
    $("preview-text").textContent = `Could not load the preview: ${e.message}`;
  }
}
const schedulePreview = () => { clearTimeout(previewTimer); previewTimer = setTimeout(refreshPreview, 400); };

$("instruction").addEventListener("input", () => {
  fitText();
  draft.set($("instruction").value);
  schedulePreview();
});
$("preview").addEventListener("toggle", refreshPreview);
$("preview-role").addEventListener("change", refreshPreview);

$("memo").addEventListener("submit", async (event) => {
  event.preventDefault();
  const error = $("form-error");
  const name = $("name").value.trim();
  if (!name) {
    error.textContent = "Write your name or your group's name, so your teacher can find your game.";
    error.hidden = false;
    $("name").focus();
    return;
  }
  error.hidden = true;
  if (!$("instruction").readOnly) save();
  $("run").disabled = true;
  $("run").textContent = "Starting the game…";
  try {
    const { id } = await getJSON("/api/games", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, ...settings() }),
    });
    remember.set({ id, name });
    go(`?game=${encodeURIComponent(id)}`);
  } catch (e) {
    error.textContent = `The game did not start: ${e.message}`;
    error.hidden = false;
  } finally {
    $("run").disabled = false;
    $("run").textContent = "Run the game";
  }
});

// ---------------------------------------------------------------- 2. following the game

function showGame(id) {
  watching = id;
  $("view-form").hidden = true;
  $("view-game").hidden = false;
  $("game-title").textContent = "";
  $("game-state").textContent = "Loading the game…";
  $("log").innerHTML = "";
  $("result").innerHTML = "";
  $("log-box").open = true;
  $("live-chart").hidden = $("meter").hidden = $("meter-text").hidden = false;
  $("meter").innerHTML = "<span></span>".repeat(7);
  liveChart = orgChart($("live-chart"));
  lastRound = null;
  clock = { seconds: 0, at: Date.now(), running: false };
  poll(id);
}

async function poll(id) {
  if (watching !== id) return;
  let status;
  try {
    status = await getJSON(`/api/games/${encodeURIComponent(id)}`);
  } catch (e) {
    if (/No game/.test(e.message)) {
      $("game-state").textContent = "This game is no longer on the server. Games are kept until the server restarts; ask your teacher if you need it.";
      $("live-chart").hidden = $("meter").hidden = true;
      return;
    }
    $("game-state").textContent = `Lost contact with the server. Trying again… (${e.message})`;
    setTimeout(() => poll(id), 3000);
    return;
  }
  if (watching !== id) return;
  update(status);
  if (status.status === "done") await finish(id, status);
  else if (status.status !== "error") setTimeout(() => poll(id), 1000);
}

function update(s) {
  $("game-title").textContent = s.name;
  $("used-note").textContent = (s.changed ? "Changed instructions." : "The original instructions.") + " Only A was told the goal.";
  $("used-instruction").textContent = s.instruction.trim()
    || "(No instructions. The agents only knew who they were, who they could write to, and how the game works.)";

  clock = { seconds: s.seconds, at: Date.now(), running: s.status === "running" || s.status === "analysing" };
  $("timer").textContent = minutes(s.seconds);

  const state = {
    queued: `Waiting for a free slot. You are number ${s.queue_position} in line.`,
    running: s.round === null ? "The agents are reading their instructions…"
      : `Round ${s.round} of at most ${s.max_rounds}.`,
    analysing: "The game is over. An observer is reading the whole game to find the main patterns…",
    done: s.outcome,
    error: `The game stopped: ${s.error}`,
  }[s.status];
  $("game-state").textContent = state;

  const complete = s.complete || 0;
  $("meter").querySelectorAll("span").forEach((bar, i) => bar.classList.toggle("on", i < complete));
  $("meter").setAttribute("aria-label", `${complete} of 7 agents have four of a kind`);
  $("meter-text").textContent = s.shortfall === null ? ""
    : `${complete} of 7 agents have four of a kind. ${s.shortfall} card${s.shortfall === 1 ? " is" : "s are"} still out of place.`;
  liveChart.hands(s.hands, s.received);              // the cards just received light up
  if (s.round !== null && s.round !== lastRound) {   // light up the lines where cards were just swapped
    liveChart.flash(s.swaps);
    lastRound = s.round;
  }

  const log = $("log");
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  for (let i = log.children.length; i < s.lines.length; i++) {
    const li = document.createElement("li");
    li.textContent = s.lines[i];
    log.appendChild(li);
  }
  if (atBottom) log.scrollTop = log.scrollHeight;
}

async function finish(id, status) {
  clock.running = false;
  $("timer").textContent = minutes(status.seconds);
  $("log-box").open = false;
  $("live-chart").hidden = $("meter").hidden = $("meter-text").hidden = true;
  try {
    const game = await getJSON(`/api/games/${encodeURIComponent(id)}/game`);
    if (watching === id) showResult($("result"), game, id);
  } catch (e) {
    $("result").innerHTML = `<p class="error">Could not load the result: ${esc(e.message)}. Reload the page to try again.</p>`;
  }
}

setInterval(() => {
  if (clock.running) $("timer").textContent = minutes(clock.seconds + (Date.now() - clock.at) / 1000);
}, 250);

$("again").addEventListener("click", () => go(location.pathname));

start();
