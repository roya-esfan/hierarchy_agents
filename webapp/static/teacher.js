// The teacher page: all games on the server, with a link to each result and a zip download of all of them.
"use strict";

const KEY = "hierarchy.teacherPassword";
const saved = { get() { try { return sessionStorage.getItem(KEY); } catch (_) { return null; } },
                set(v) { try { sessionStorage.setItem(KEY, v); } catch (_) { /* storage blocked */ } } };
let password = saved.get();

const STATUS = { queued: "Waiting in line", running: "Playing", analysing: "Being analysed" };

let openTexts = new Set();      // keeps the texts you opened open when the list refreshes

function instructions(g) {
  if (!g.changed) return "Original";
  return `<details data-id="${esc(g.id)}"${openTexts.has(g.id) ? " open" : ""}><summary>Changed</summary><div class="typed">${esc(g.instruction.trim() || "(deleted everything)")}</div></details>`;
}

async function load() {
  const games = await getJSON("/api/teacher/games", { headers: { "X-Teacher-Password": password } });
  $("login").hidden = true;
  $("games").hidden = false;
  openTexts = new Set([...document.querySelectorAll("#rows details[open]")].map((d) => d.dataset.id));
  const done = games.filter((g) => g.status === "done").length;
  $("summary").textContent = `${games.length} game${games.length === 1 ? "" : "s"}, ${done} finished. The list updates every 10 seconds.`;
  $("rows").innerHTML = games.map((g) => `<tr>
      <td>${esc(g.created.replace("T", " ").slice(0, 16))}</td>
      <td><a href="/?game=${encodeURIComponent(g.id)}" target="_blank" rel="noopener">${esc(g.name)}</a></td>
      <td class="instructions">${instructions(g)}</td>
      <td>${esc(g.status === "done" ? g.outcome : g.status === "error" ? `Error: ${g.error}` : STATUS[g.status])}</td>
      <td>${minutes(g.seconds)}</td>
    </tr>`).join("") || '<tr><td colspan="5">No games yet. They appear here as soon as a student clicks “Run the game”.</td></tr>';
}

async function tryLoad() {
  try {
    await load();
  } catch (e) {
    $("login").hidden = false;
    $("games").hidden = true;
    $("login-error").textContent = e.message;
    $("login-error").hidden = false;
  }
}

$("login").addEventListener("submit", (event) => {
  event.preventDefault();
  password = $("password").value;
  saved.set(password);
  tryLoad();
});

$("refresh").addEventListener("click", tryLoad);

$("download").addEventListener("click", async () => {
  const button = $("download");
  button.disabled = true;
  button.textContent = "Preparing the zip…";
  try {
    const response = await fetch("/api/teacher/zip", { headers: { "X-Teacher-Password": password } });
    if (!response.ok) throw new Error(`The download failed (${response.status}).`);
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = `hierarchy_games_${new Date().toISOString().slice(0, 10)}.zip`;
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (e) {
    alert(e.message);
  } finally {
    button.disabled = false;
    button.textContent = "Download all games (.zip)";
  }
});

setInterval(() => { if (!$("games").hidden) load().catch(() => {}); }, 10000);
if (password) tryLoad();
