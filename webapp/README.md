# The student web app

A web page where students rewrite the instructions for the seven agents, run one game with
OpenAI's GPT-6 Luna, and watch it live. Afterwards they see a short analysis of the main patterns, the agents'
answers in the debrief interviews, and the whole game round by round. You see every game at `/teacher`.

- The page shows the original instructions. Students click **Change** and can edit them, add to them, or
  delete everything and write their own. All seven agents get the same text.
- The game adds the rest of each agent's prompt itself: who the agent is, who it can write to, and how the
  game works. Only A is told the goal. Students who want everyone to know it write it into the text.
- The barriers built into the game hold whatever students write: agents can only write to their own leader
  and subordinates, only a leader can ask for cards, and cards are only swapped, 1 or 2 at a time. A written
  rule such as "You may not show your cards to your leader" is only text, so students can remove it.
- Everyone plays the same card deal (deal 1, 60 rounds at most), so games can be compared.
- The games run on **your** API key. Students never see it.

## How it is put together

| File | What it does |
|---|---|
| `app.py` | The web server: the pages and the API they call. Settings are listed at the top. |
| `games.py` | Runs the games in the background (at most 40 at once; more wait in a queue) and saves them. |
| `analysis.py` | The analysis agent's instructions. Edit `ANALYST_TASK` to change what it looks for. |
| `static/` | The pages: `index.html` + `student.js` for students, `teacher.html` + `teacher.js` for you. |

There is no database. A finished game is saved as a file on the server. On Render's free plan those
files are deleted when the app restarts, so **download all games at the end of each session**.

## Try it on your own computer

```bash
pip install -r requirements.txt -r webapp/requirements.txt

# Free: random test agents and a placeholder analysis
HIERARCHY_TEST=1 TEACHER_PASSWORD=test uvicorn webapp.app:app

# Real games: put ANTHROPIC_API_KEY in .env first
TEACHER_PASSWORD=choose-one uvicorn webapp.app:app
```

Open http://127.0.0.1:8000 (students) and http://127.0.0.1:8000/teacher (you). On Windows PowerShell, set
the variables first, e.g. `$env:HIERARCHY_TEST="1"; $env:TEACHER_PASSWORD="test"; uvicorn webapp.app:app`.

## Put it online with Render (free)

You do this once. It takes about 10 minutes. `render.yaml` in the repository describes the app, so Render
sets most of it up by itself.

1. Make a free account at [render.com](https://render.com) (signing in with GitHub is easiest).
2. Click **New → Blueprint**. Connect your GitHub account if asked, give Render access to this
   repository, and choose it.
3. Render shows one service, `hierarchy`, on the **Free** plan, and asks for two values:
   - `ANTHROPIC_API_KEY`: your Anthropic API key.
   - `TEACHER_PASSWORD`: a password for the teacher page.
4. Click **Deploy Blueprint**. After a few minutes the service is **Live**. Its address is at the top
   of the service page, like `https://hierarchy-xxxx.onrender.com`. Give students that link.

**Your teacher page** is the same address with `/teacher` at the end, e.g.
`https://hierarchy-xxxx.onrender.com/teacher`. Log in with the `TEACHER_PASSWORD` you chose. Students
are not shown a link to it.

The agents play with OpenAI's `gpt-6-luna` (`MODEL`), so the app needs your OpenAI key as `OPENAI_API_KEY`
under **Environment**. The analysis after each game is one call to a stronger model (`ANALYSIS_MODEL`,
default `gpt-6.2-sol`). Set `MODEL` to `claude-haiku-5-5` to play with Claude instead (that needs
`ANTHROPIC_API_KEY`), and `ANALYSIS_MODEL` to choose another analysis model, e.g. `gpt-6.2-astra`.

To get changes from GitHub later: open the service → **Manual Deploy → Deploy latest commit**. Render never
deploys by itself, because a deploy restarts the app and deletes the games saved on it. You change the key,
the password or the settings below under **Environment**.

## Before and after each class

- **Set a spend limit** in the [Anthropic Console](https://console.anthropic.com) (Settings → Limits).
  Anyone with the link can start games on your key. A full game costs roughly what one game in the
  Colab notebook costs.
- **Open the link a few minutes before class.** The free app sleeps after 15 minutes without visitors,
  and takes about a minute to wake up.
- **Keep the teacher page open during class.** It refreshes every 10 seconds, which keeps the app awake
  even if every student closes their page while their game is still running. A sleeping app stops the
  games that were running.
- **Do not deploy during class.** A deploy restarts the app and deletes the saved games.
- **Download all games at the end** from `/teacher`. The zip has, for every game, the log (`.json`, opens
  in `replay.html`) and the whole game as text (`_full_game.txt`), plus `overview.csv`.

## If something goes wrong

- **"Missing API key"** in a game: add `ANTHROPIC_API_KEY` under **Environment** in the service and save.
  Render restarts the app.
- **Many API errors when the whole class plays at once**: your key's rate limit is reached. Add
  `CALLS_PER_GAME` (e.g. 2) or `MAX_GAMES` under **Environment**, or ask Anthropic for a higher limit.
- **The teacher page says it is off**: add `TEACHER_PASSWORD` under **Environment**.
- **The page takes a minute to open**: the app was asleep and is waking up. Wait and reload.
