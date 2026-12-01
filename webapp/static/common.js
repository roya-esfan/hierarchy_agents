// Shared by the student page and the teacher page: the org chart and the result view.
"use strict";

const ROLES = ["A", "B", "C", "D", "E", "F", "G"];
const LEADER = { B: "A", C: "A", D: "B", E: "B", F: "C", G: "C" };
const CARD = { "ess": "A", "konge": "K", "dame": "Q", "knekt": "J", "tier": "10", "nier": "9", "åtter": "8" };
const CARD_NAME = { "ess": "ace", "konge": "king", "dame": "queen", "knekt": "jack", "tier": "ten", "nier": "nine", "åtter": "eight" };
const ORDER = ["ess", "konge", "dame", "knekt", "tier", "nier", "åtter"];
const OUTCOME = { "løst": "Solved", "stillstand": "Standstill", "tidsgrense": "Time limit", "api_feil": "Stopped" };

const $ = (id) => document.getElementById(id);

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function sortCards(cards) {
  return [...(cards || [])].sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b));
}

function cardNames(cards) {
  return sortCards(cards).map((c) => CARD_NAME[c] || c).join(", ") || "–";
}

function isComplete(cards) {
  return cards && cards.length === 4 && cards.every((c) => c === cards[0]);
}

function minutes(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// Light formatting for the agents' own text: **bold** and line breaks.
function prose(text) {
  return esc(text).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .split(/\n{2,}/).map((p) => `<p>${p.replace(/\n/g, "<br>")}</p>`).join("");
}

async function getJSON(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg.replace(/^Value error, /, "")).join(" ") : body.detail;
    } catch (_) { /* not JSON */ }
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return response.json();
}

// ---------------------------------------------------------------- the org chart

// Draws the seven agents with lines between leaders and subordinates. With `pick`, the agents are buttons.
function orgChart(container, { pick = null, selected = null } = {}) {
  const tag = pick ? "button" : "div";
  container.innerHTML = '<svg aria-hidden="true"></svg>' + ROLES.map((r) =>
    `<${tag} class="node" data-role="${r}"${pick ? ` type="button" aria-pressed="${r === selected}"` : ""}>` +
    `<span class="who">${r}</span><span class="hand"></span></${tag}>`).join("");
  if (pick) {
    container.querySelectorAll("button.node").forEach((b) => b.addEventListener("click", () => {
      container.querySelectorAll("button.node").forEach((x) => x.setAttribute("aria-pressed", x === b));
      pick(b.dataset.role, b);
    }));
  }
  // One line per subordinate, to its leader. The lines are made once and only moved when the layout
  // changes, so a line that is lighting up keeps its animation.
  const svg = container.querySelector("svg");
  svg.innerHTML = Object.keys(LEADER).map((r) => `<line data-to="${r}"/>`).join("");
  const draw = () => {
    const box = container.getBoundingClientRect();
    const centre = (r) => {
      const n = container.querySelector(`[data-role="${r}"]`).getBoundingClientRect();
      return [n.left + n.width / 2 - box.left, n.top + n.height / 2 - box.top];
    };
    Object.entries(LEADER).forEach(([r, leader]) => {
      const [x1, y1] = centre(leader), [x2, y2] = centre(r);
      const line = svg.querySelector(`[data-to="${r}"]`);
      Object.entries({ x1, y1, x2, y2 }).forEach(([k, v]) => line.setAttribute(k, v));
    });
  };
  draw();
  new ResizeObserver(draw).observe(container);
  return {
    // `received`: the cards each agent just got in a swap; they light up. A hand is only redrawn when
    // its cards change, so a card that is lighting up keeps its animation while the page polls.
    hands(hands, received = {}) {
      ROLES.forEach((r) => {
        const node = container.querySelector(`[data-role="${r}"]`);
        const cards = hands ? hands[r] : null;
        const key = cards ? sortCards(cards).join(",") : "";
        if (node.dataset.cards === key) return;
        node.dataset.cards = key;
        const fresh = [...(received[r] || [])];
        node.querySelector(".hand").innerHTML = cards ? sortCards(cards).map((c) => {
          const i = fresh.indexOf(c);
          if (i >= 0) fresh.splice(i, 1);
          return `<span class="card${i >= 0 ? " new" : ""}">${CARD[c] || c}</span>`;
        }).join("") : "";
        node.classList.toggle("done", isComplete(cards));
        node.setAttribute("aria-label", cards ? `${r}: ${cardNames(cards)}` : r);
      });
      draw();
    },
    flash(pairs) {
      (pairs || []).forEach(([a, b]) => {
        const sub = LEADER[a] === b ? a : LEADER[b] === a ? b : null;
        const line = sub && svg.querySelector(`[data-to="${sub}"]`);
        if (!line) return;
        line.classList.remove("swap");
        line.getBoundingClientRect();          // restart the animation if it is still running
        line.classList.add("swap");
      });
    },
  };
}

// ---------------------------------------------------------------- the result of a finished game

function stamp(m) {
  const solved = m.utfall === "løst";
  const detail = solved ? `in ${m.runder} rounds` : `after ${m.runder} rounds, ${m.uorden_slutt} cards short`;
  return `<div class="stamp${solved ? " solved" : ""}" role="status"><strong>${OUTCOME[m.utfall] || m.utfall}</strong><span>${detail}</span></div>`;
}

function analysisHTML(analysis) {
  if (!analysis) return "";
  if (analysis.error) return `<h2>What happened</h2><p class="note">${esc(analysis.error)}</p>`;
  return `<h2>What happened</h2><p>${esc(analysis.outcome)}</p>` +
    `<p class="subhead">The main patterns, most important first</p><ol class="patterns">` +
    analysis.patterns.map((p) => `<li><h3>${esc(p.headline)}</h3><p>${esc(p.explanation)}</p>` +
      (p.evidence ? `<p class="evidence">${esc(p.evidence)}</p>` : "") + "</li>").join("") + "</ol>";
}

function eventHTML(e) {
  const q = (t) => `“${esc(t)}”`;
  switch (e.type) {
    case "melding":
      return `<p class="event">${e.fra} → ${e.til}: ${q(e.tekst)}${e.tapt ? " [lost]" : ""}${e.avkortet ? " [cut off]" : ""}</p>`;
    case "foresporsel":
      return `<p class="event">${e.fra} asks ${e.til} for ${e.gir.length} card(s), offering ${cardNames(e.gir)}</p>`;
    case "bytte":
      return `<p class="event swap">Swap ${e.fra} ⇄ ${e.til}: ${e.fra} gave ${cardNames(e.fra_ga)}, ${e.til} gave ${cardNames(e.til_ga)}</p>`;
    case "avslag":
      return `<p class="event">${e.til} declined the request from ${e.fra}</p>`;
    case "trukket":
      return `<p class="event">${e.fra} withdrew the request to ${e.til}</p>`;
    case "avvist":
      return `<p class="event rejected">Rejected (${e.rolle}, ${esc(e.handling)}): ${esc(e.grunn)}</p>`;
    default:
      return "";
  }
}

function roundsHTML(rounds) {
  return rounds.map((rd) => {
    const swaps = rd.hendelser.filter((e) => e.type === "bytte").length;
    const messages = rd.hendelser.filter((e) => e.type === "melding").length;
    const thoughts = Object.entries(rd.handlinger || {}).filter(([, h]) => h && h.notater)
      .map(([r, h]) => `<p class="thought"><b>${r} thinks</b>${esc(h.notater)}</p>`).join("");
    return `<details class="round"><summary>Round ${rd.runde}: ${rd.uorden_etter} cards out of place, ` +
      `${messages} message${messages === 1 ? "" : "s"}, ${swaps} swap${swaps === 1 ? "" : "s"}</summary><div class="body">` +
      `<div class="hands">${ROLES.map((r) => `<span><b>${r}</b> ${cardNames(rd.hender_start[r])}</span>`).join("")}</div>` +
      thoughts + rd.hendelser.map(eventHTML).join("") + "</div></details>";
  }).join("");
}

// Fills `container` with the whole result: stamp, analysis, interviews, rounds and downloads.
function showResult(container, game, gameId) {
  const web = game.web || {};
  container.innerHTML =
    stamp(game.maalinger) +
    analysisHTML(web.analysis) +
    `<h2>The interviews after the game</h2>
     <p class="note">Each agent was asked:</p>
     <ol class="questions">${game.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ol>
     <p class="note">Choose an agent to read its answers. The cards are the ones it ended with.</p>
     <div class="org" id="interview-chart"></div>
     <div class="bubble" id="bubble" aria-live="polite"></div>
     <h2>Round by round</h2>
     <p class="note">What every agent thought and did. Open a round to read it.</p>
     <div>${roundsHTML(game.runder)}</div>
     <h2>Download</h2>
     <div class="actions">
       <a class="plain" href="/api/games/${gameId}/log" download>The game log (.json, opens in replay.html)</a>
       <a class="plain" href="/api/games/${gameId}/text" download>The whole game as text (.txt)</a>
     </div>`;
  const bubble = container.querySelector("#bubble");
  const chartBox = container.querySelector("#interview-chart");
  const show = (role, node) => {
    bubble.innerHTML = `<h3>${role} answers</h3>` + prose(game.debrief[role] || "(No answer.)");
    const box = chartBox.getBoundingClientRect(), n = node.getBoundingClientRect();
    bubble.style.setProperty("--tail", `${n.left + n.width / 2 - box.left}px`);
  };
  const chart = orgChart(chartBox, { pick: show, selected: "A" });
  chart.hands(game.slutt_hender);
  show("A", chartBox.querySelector('[data-role="A"]'));
}
