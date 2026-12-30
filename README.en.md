<a id="readme-top"></a>

<p align="right"><a href="README.md">한국어</a> | <strong>English</strong></p>

<div align="center">
  <a href="https://github.com/eeseuju/my-home">
    <img src="images/logo.png" alt="Globee House snow globe" width="220">
  </a>

  <h1>Globee House</h1>

  <p>
    <strong>Globee: little friends who look after your day</strong>
    <br />
    A personal lifestyle manager where fairies in a snow globe take care of your everyday chores.
    <br />
    The fairies prepare the work. You always make the decision.
  </p>

[![Contributors][contributors-shield]][contributors-url]
[![Issues][issues-shield]][issues-url]
[![Python][Python-badge]][Python-url]
[![LangGraph][LangGraph-badge]][LangGraph-url]
[![FastAPI][FastAPI-badge]][FastAPI-url]
[![PostgreSQL][Postgres-badge]][Postgres-url]

  <p>
    <a href="#demo">Watch the demo</a>
    &middot;
    <a href="#agents">Meet the fairies</a>
    &middot;
    <a href="#getting-started">Get started</a>
    &middot;
    <a href="docs/architecture.md">Architecture docs (Korean)</a>
  </p>
</div>

<a id="demo"></a>

<div align="center">
  <img src="images/demo.gif" alt="Globee House demo: turning fairies on, approving a suggestion so it lands in the calendar and Discord, and undoing everything when a step fails" width="100%">
  <br />
  <sub>Demo of the Globee House web UI (in Korean). It runs on sample data. Calendar, Todoist and Discord panels tagged "실제 화면" are captures of the real apps; the others are recreations.</sub>
</div>

<br />

<details>
  <summary>Table of Contents</summary>
  <ol>
    <li><a href="#demo">Demo</a></li>
    <li>
      <a href="#about-the-project">About The Project</a>
      <ul>
        <li><a href="#agents">Fairies (Agents)</a></li>
        <li><a href="#house">Inside Globee House</a></li>
        <li><a href="#approval">Ask First, Undo on Failure</a></li>
        <li><a href="#current-status">Current Status</a></li>
        <li><a href="#built-with">Built With</a></li>
      </ul>
    </li>
    <li>
      <a href="#how-it-works">How It Works</a>
      <ul>
        <li><a href="#architecture">Architecture</a></li>
        <li><a href="#workflow">Common Flow</a></li>
        <li><a href="#external-tools">External Tools</a></li>
        <li><a href="#safety">Safety</a></li>
      </ul>
    </li>
    <li>
      <a href="#getting-started">Getting Started</a>
      <ul>
        <li><a href="#prerequisites">Prerequisites</a></li>
        <li><a href="#installation">Installation</a></li>
      </ul>
    </li>
    <li><a href="#usage">Usage</a></li>
    <li><a href="#testing">Tests and Scenarios</a></li>
    <li><a href="#roadmap">Roadmap</a></li>
    <li><a href="#project-structure">Project Structure</a></li>
    <li><a href="#contributing">Contributing</a></li>
    <li><a href="#team">Team</a></li>
    <li><a href="#acknowledgments">Acknowledgments</a></li>
    <li><a href="#copyright">Copyright</a></li>
  </ol>
</details>



<!-- ABOUT THE PROJECT -->
<a id="about-the-project"></a>
## About The Project

Everyday chores are scattered across many apps. Checking a single jeonse listing means jumping between a price site, a notepad and a calendar; expiry dates in the fridge live only in your memory; and a new workout habit rarely survives past day three.

**Globee House** hands these chores to fairies, called Globees, inside snow globes. You keep one globe per living space, such as home or work, and install the agents you need inside it.

| On screen | In code | Meaning |
| --- | --- | --- |
| Snow globe | `Workspace` | A space such as home or work |
| Agent type | `Agent` | Code that implements the contract. Written once |
| Fairy in a globe | `AgentInstallation` | An agent installed in a specific globe, with its settings |

* **Agents we actually use:** Each teammate builds agents for their own daily life.
* **The platform owns shared features:** Approval, notifications, audit logs and rollback come from `core`. An agent only has to follow the contract to plug in.
* **Knows when to stop:** It pauses before external changes, undoes what it already changed when something fails midway, and hands over to a person when it cannot undo.
* **Personal:** One globe is used by one person only. Friends with an invite code can look around the room and sign the guestbook, but they never see your records.
* **Works without connections:** With no Google Calendar or Todoist connected, events and tasks are saved inside the app (except for the server owner, who uses the values in `.env`).

<a id="agents"></a>
### Fairies (Agents)

Turn on only the fairies you need. Everyone's set can be different.

<table>
  <tr>
    <td align="center" width="25%">
      <img src="images/globies/calendar.webp" alt="Calendar Globee" height="180"><br />
      <strong>Calendar Globee</strong> <code>calendar</code><br />
      <sub>Adds dated plans to your calendar and warns about overlaps</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/workout.webp" alt="Fit Globee" height="180"><br />
      <strong>Fit Globee</strong> <code>workout</code><br />
      <sub>Reads your log and suggests a workout only when needed</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/fridge.webp" alt="Fridge Globee" height="180"><br />
      <strong>Fridge Globee</strong> <code>fridge</code><br />
      <sub>Remembers your groceries and picks dinner from them</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/organizer.webp" alt="Outing Globee" height="180"><br />
      <strong>Outing Globee</strong> <code>organizer</code><br />
      <sub>Suggests places and gifts for upcoming plans</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="25%">
      <img src="images/globies/forge.webp" alt="Diary Globee" height="180"><br />
      <strong>Diary Globee</strong> <code>forge</code><br />
      <sub>Turns excuses in your diary into 10-minute tasks</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/dog.webp" alt="Detective Globee" height="180"><br />
      <strong>Detective Globee</strong> <code>dog</code><br />
      <sub>Reads jeonse listings and looks for signs of fraud</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/translator.webp" alt="Translator Globee" height="180"><br />
      <strong>Translator Globee</strong> <code>translator</code><br />
      <sub>Turns audio and video from email into Korean and English subtitles</sub>
    </td>
  </tr>
</table>

| Agent | Code name | Owner | When it runs | External tools |
| --- | --- | --- | --- | --- |
| Calendar Fairy | `calendar` | Justine Won | Right after a request (5-minute schedule for leftovers) | Google Calendar, Discord |
| [Workout Agent](src/globee/agents/workout/README.md) | `workout` | Myungji Lee | Daily at 06:30, on request | Open-Meteo (read), Google Calendar, Discord |
| Fridge Keeper | `fridge` | Justine Won | When you add groceries; dinner ideas around 18:00 | Google Sheets and Food Safety Korea recipes (read), Discord |
| Meetup Course Manager | `organizer` | Justine Won | Daily at 09:00, on request | Google Calendar, Google Sheets, Seoul food tourism DB, web search (all read) |
| Mentality Forge | `forge` | Seungju Lee | When you submit a post | Google Calendar (reads free time), Todoist, Discord |
| Jeonse Fraud Detector | `dog` | Seungju Lee | Right after a listing is submitted (5-minute schedule for leftovers) | Public data (read), Google Calendar, Discord |
| Translator Fairy | `translator` | Justine Won | Checks new email every 5 minutes (separate program on a laptop) | Gmail, Google Drive, Dropbox, Naver large attachments (all read) |

Outing Globee never changes the calendar itself. It hands the final plan to Calendar Globee, which asks for approval. For gifts, it keeps helping until you decide: ask for other ideas, change the type and budget, or have it ask again the next day.

Translator Globee writes nothing outside, so it has no approval card. Instead, Discord question cards ask whether to start and, when both languages are spoken, which one to translate into. Subtitles are saved only on the user's laptop, and a person reviews and delivers them.

<a id="house"></a>
### Inside Globee House

A 3D cottage with an open roof sits inside the snow globe, and the fairies you turned on live in it.

<table>
  <tr>
    <td width="50%"><img src="images/house-room.webp" alt="New Year room: Globees sit around a round table eating rice cake soup in the 3D room inside the snow globe"></td>
    <td width="50%"><img src="images/house-visit.webp" alt="Visiting a friend's globe with an invite code and signing the guestbook"></td>
  </tr>
  <tr>
    <td valign="top"><strong>A shared room.</strong> Click a Globee to open its card on the right. The room and the view outside follow the time and weather.</td>
    <td valign="top"><strong>Visiting.</strong> Use an invite code to visit a friend's room, meet the Globees they turned on and sign the guestbook.</td>
  </tr>
</table>

* **3D props:** The rabbit, polaroid and keepsakes react to clicks. Keepsakes grow as you work with your Globees.
* **Holiday rooms:** The room changes on its own when the day comes, and you can preview it any time. At New Year the Globees sit around a round table eating rice cake soup (tteokguk), and they stand up and bow when you click the table (pictured above). At Christmas a big tree stands by the fireplace, and on your birthday a big cake sits in the middle of the room.
* **Affinity and scenery:** Finished work earns snacks. Give snacks to get closer, and an aurora appears over the globe.
* **Easy start:** Fit Globee's card opens with two large buttons. Each Globee has the buttons it needs, so there are no commands to memorize.
* **My globe:** Engrave your ID on the base, connect or disconnect outside apps, and erase the data each Globee has collected.

> The UI code is not in this repo yet. The API it calls is in `dev` ([API server and Discord bot](#api)).

<a id="approval"></a>
### Ask First, Undo on Failure

<table>
  <tr>
    <td width="50%"><img src="images/step-ask.webp" alt="Fit Globee suggests a 60-minute upper-body workout and offers to add it, go lighter or skip today"></td>
    <td width="50%"><img src="images/step-done.webp" alt="After approval, Calendar Globee leaves a Google Calendar event and a Discord card"></td>
  </tr>
  <tr>
    <td valign="top"><strong>1. It asks first.</strong> It shows what it will create and waits. If you decline, nothing changes.</td>
    <td valign="top"><strong>2. It writes after approval.</strong> Only then does it write to Calendar, Todoist or Discord, and it re-reads the result to check.</td>
  </tr>
  <tr>
    <td width="50%"><img src="images/step-undo.webp" alt="When Discord fails, the tasks created earlier are deleted in reverse order"></td>
    <td width="50%"><img src="images/step-warn.webp" alt="Detective Globee shows the jeonse ratio of a listing and why it looks risky"></td>
  </tr>
  <tr>
    <td valign="top"><strong>3. It undoes failures.</strong> If one step is refused, earlier ones are deleted in reverse order. If it cannot delete them, it hands over to a person.</td>
    <td valign="top"><strong>4. It shows its reasons.</strong> When something looks risky, it lists the evidence. Whether to go is up to you.</td>
  </tr>
</table>

<a id="current-status"></a>
### Current Status

| Item | Status |
| --- | --- |
| Architecture and agent contract design | ✅ [docs/architecture.md](docs/architecture.md) |
| core: contract, state transitions, error types | ✅ Done |
| core: minimal runner (intake, business-key dedup, wait for approval and resume, re-check after execution) | ✅ Done |
| Shared Neon tables and migrate, SQLAlchemy 2.0 models | ✅ Done |
| core: web API (globe list, intake, run list, approval card, approval decision) | ✅ Done (login with one test token when neither Keycloak nor Supabase is set up; 403 if you do not own the globe) |
| Google Calendar adapter | ✅ Done |
| CI (Ruff, import direction check, pytest with coverage, Gitleaks) | ✅ Done |
| Calendar Fairy, Meetup Course Manager, Fridge Keeper | ✅ Implemented. Automated tests use fake external services |
| Workout Agent (log → suggestion from missed body parts and free time → approval → calendar event and routine card) | ✅ Basic suggestions implemented. Checked through approval on a test calendar and Discord ([#108](https://github.com/eeseuju/my-home/issues/108)) |
| Jeonse Fraud Detector (read listing → jeonse ratio from actual trade prices → approval → calendar event with a checklist and Discord card) | ✅ Implemented. Automated tests use fake external services |
| Mentality Forge (sort out a post → to-do bill → approval → Todoist tasks due 10 minutes apart, Discord) | ✅ Implemented. Automated tests use fake external services |
| Translator Fairy (find request emails → ask to start → transcribe → translate → polish → original and translated subtitles) | ✅ First version ([#137](https://github.com/eeseuju/my-home/pull/137), [#141](https://github.com/eeseuju/my-home/pull/141)). Checked with English videos of about a minute. Korean videos, videos with several speakers and long videos not checked yet |
| Discord bot (questions, approval buttons, commands) | ✅ Implemented |
| core: automatic undo (in reverse order after a mid-run rejection), stale-run cleanup function | ✅ Done |
| core: scheduler (scheduled runs, automatic approval expiry, stale-run cleanup) | ✅ Done (runs while the API server is up) |
| core: login token check (Keycloak, Supabase) | ✅ Done (active when `KEYCLOAK_ISSUER` or `SUPABASE_URL` is set) |
| core: outside app connections (Google Calendar, Todoist, Discord webhook) | ✅ API done. Values are stored encrypted. Not checked with real Google or Todoist accounts yet ([#145](https://github.com/eeseuju/my-home/pull/145)) |
| core: use without connections (events and tasks saved in the app DB) | ✅ Done ([#146](https://github.com/eeseuju/my-home/pull/146)) |
| core: invite codes, visit counts, guestbook | ✅ API done ([#146](https://github.com/eeseuju/my-home/pull/146)) |
| core: erase my data per Globee, encrypted listing text | ✅ Done ([#143](https://github.com/eeseuju/my-home/pull/143)) |
| core: admin API (failed runs, settings and their history) | ✅ Done ([#140](https://github.com/eeseuju/my-home/pull/140)) |
| Server deployment scripts (Ubuntu, Caddy, systemd) | ✅ Added ([#147](https://github.com/eeseuju/my-home/pull/147)) |
| adapters: LLM usage records (Phoenix) | ✅ Done (active when `PHOENIX_COLLECTOR_ENDPOINT` is set) |
| core: notifications (outbox → Discord, quiet hours, up to 3 tries) | ✅ Done (runs while the API server is up) |
| Web (Globee House: 3D room, approval cards, dashboard, visiting) | 🚧 Screens and sample-data demo done, not merged into `dev` yet. The workout log page (`/workout`) is in `dev` |
| T1–T8 scenario tests | 🚧 Automated for the Jeonse Fraud Detector, Mentality Forge and Calendar Fairy flow (fake external services). Real-service results are being added to the [test plan](docs/test-plan.md) (Korean) |

<a id="built-with"></a>
### Built With

* [![Python][Python-badge]][Python-url] 3.13, [uv](https://docs.astral.sh/uv/)
* [![LangGraph][LangGraph-badge]][LangGraph-url]
* [![FastAPI][FastAPI-badge]][FastAPI-url]
* [![PostgreSQL][Postgres-badge]][Postgres-url] [Neon](https://neon.tech), [SQLAlchemy 2.0](https://docs.sqlalchemy.org/) (driver: psycopg)
* [Pydantic](https://docs.pydantic.dev/): validation of settings and LLM output
* [Keycloak](https://www.keycloak.org/) (login), [Phoenix](https://phoenix.arize.com/) (LLM usage records), [discord.py](https://discordpy.readthedocs.io/) (bot)
* [![Three.js][Three-badge]][Three-url] Globee House 3D web UI (not merged into `dev` yet)

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- HOW IT WORKS -->
<a id="how-it-works"></a>
## How It Works

<a id="architecture"></a>
### Architecture

```mermaid
flowchart LR
  U["User"] --> WEB["web/<br/>3D globe, approval inbox"]
  WEB --> API["core/api"]
  subgraph Platform["core/"]
    API --> RUN["runner: run and resume"]
    SCH["scheduler"] --> RUN
    APR["approvals"]
    CMP["compensation: undo"]
    OUT["outbox: notifications"]
    AUD["audit log"]
  end
  subgraph Agents["agents/"]
    A1["calendar"]
    A2["workout"]
    A3["fridge"]
    A4["organizer"]
    A5["forge"]
    A6["dog"]
    A7["translator"]
  end
  RUN --> Agents
  Agents -->|only through ctx| APR & CMP & OUT & AUD
  CMP --> ADP["adapters/ external tools"]
  OUT --> ADP
  Platform --> DB[("Neon")]
```

* **`core/`**: Provides running, approval, notifications, audit logs, rollback and scheduling. It does not know any agent by name; it only loops over the registered list.
* **`agents/{name}/`**: Each owner edits only their own folder. Agents never import each other (checked by `lint-imports` in CI).
* **`adapters/`**: Shared connections to external tools. Calendar, to-do app and messenger sit behind interfaces (ports) so they can be swapped.
* **External writes go only through `Action`** (do / undo / verify / find_existing), so approval, auditing and rollback are attached automatically.
* **Important decisions are made by rule code.** The LLM only extracts and polishes text.

See [docs/architecture.md](docs/architecture.md) (Korean) for the contract, state transitions and tables.

<a id="workflow"></a>
### Common Flow

Every agent except the Translator Fairy works in the same order. The Translator Fairy writes nothing outside and takes a long time, so a separate program runs it (see [Translator Fairy](#translator)).

```text
1. Start      Schedule or user input. No new run if the business key was already handled
2. Gather     The agent collects what it needs
3. Structure  The LLM structures text, validated by a schema (FAILED after retries)
4. Decide     Rule code decides whether there is work to do (SKIPPED if not)
5. Approve    Pause and show an approval card → approve / reject / expire after 24 hours
6. Execute    After approval, run Actions in order, then re-check all of them
7. Recover    On a midway failure, undo in reverse order. MANUAL_REQUIRED if it cannot undo or the result is unknown
```

<a id="external-tools"></a>
### External Tools

| Agent | Read | Write (after approval, undoable) |
| --- | --- | --- |
| Jeonse Fraud Detector | Public Data Portal (MOLIT transaction prices, etc.) | Google Calendar viewing event (with a checklist), Discord viewing card |
| Workout Agent | Open-Meteo weather | Google Calendar workout event, messenger routine card |
| Fridge Keeper | Google Sheets and Food Safety Korea recipes | Discord recipe card |
| Calendar Fairy | Overlapping Google Calendar events | Google Calendar event, Discord plan card |
| Meetup Course Manager | Google Calendar, Google Sheets, Seoul food tourism DB, web search | None (handed to the Calendar Fairy) |
| Mentality Forge | Free time in Google Calendar | Todoist tasks (due 10 minutes apart), Discord bill |
| Translator Fairy | Gmail, Google Drive, Dropbox, Naver large attachments | None (subtitles saved to a laptop folder) |

* **Notifications are not business messages.** Approval requests and result notices sent through Discord webhooks are not undone and do not count as external tools. Business results posted after approval, such as the Workout Agent's routine card, are `Action`s and can be rolled back.
* **Connections belong to each globe.** A connected value is used first; without one, only the server owner falls back to `.env`. For anyone else with no connection, events and forge tasks are saved in the app DB and Discord steps are skipped.
* **One shared service account for calendars.** Invite the service account email to your own calendar. The owner's calendar ID stays only in `.env`, and values connected in the UI are stored encrypted. In a shared calendar, titles start with a tag such as `[전세]` or `[운동]`.
* We connect only to official public APIs of external services.

<a id="safety"></a>
### Safety

These are the shared policies `core` will guarantee. Some are not implemented yet (see [Current Status](#current-status)).

* **No changes before approval:** External writes always happen after approval. Only the globe owner, logged in on the web, can approve; opening a link does not approve. No setting can turn this off.
* **Duplicate protection:** Only one run exists per `(installation, business key, attempt)`, and an approval that was already decided is not processed again (409).
* **A timeout is not a failure:** If a write result is unclear, check with `find_existing`; if still unknown, hand over as `MANUAL_REQUIRED`.
* **Rollback:** After a partial success followed by a failure, `undo` → `verify` in reverse creation order. If anything remains, hand it to a person with the remaining external IDs.
* **Quiet hours:** Notifications from 23:00 to 08:00 are batched and sent at 08:00.
* **Audit log:** Append-only. No secrets, full addresses or text written by the user.
* **Your data:** Listing text and forge posts are stored encrypted and deleted after a set time. The globe owner can erase everything one Globee has collected. Run and approval records remain, as do events, tasks and Discord posts already created.
* **LLM:** At most 3 calls per run (for the Translator Fairy, up to 8 calls per batch of text for translating, polishing and checking, each tried up to 3 times), with output validated by a schema. External text and LLM output are not trusted; only allowed tools and targets run.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- GETTING STARTED -->
<a id="getting-started"></a>
## Getting Started

<a id="prerequisites"></a>
### Prerequisites

* Python 3.13
* [uv](https://docs.astral.sh/uv/getting-started/installation/)
* A Postgres database: one [Neon](https://neon.tech) project (or local Postgres 18)
* A Google Cloud service account key file and a **test** calendar (invite the service account email to the calendar)
* Keys depending on the agent: LLM API key, Public Data Portal serviceKey, Todoist token, Discord bot token (a webhook URL if you do not use the bot)

> Make every external change only in test accounts and test calendars. Do not share key files between teammates; each person creates their own.

<a id="installation"></a>
### Installation

1. Clone the repo.
   ```sh
   git clone https://github.com/eeseuju/my-home.git
   cd my-home
   ```
2. Install dependencies.
   ```sh
   uv sync
   ```
3. Fill in environment variables. Never commit `.env`. The full list is in [.env.example](.env.example).
   ```sh
   cp .env.example .env
   ```
   Just starting the API server needs only `DATABASE_URL` and `API_TEST_TOKEN`. To run the Jeonse Fraud Detector all the way through, in the demo or the server, replace all of the values below with real ones; if one is missing the run can fail.
   ```env
   DATABASE_URL=your-neon-url
   GOOGLE_SERVICE_ACCOUNT_FILE=./secrets/sa.json
   GOOGLE_CALENDAR_ID=xxxx@group.calendar.google.com
   API_TEST_TOKEN=your-test-token   # only for the API server without Keycloak or Supabase; at least 32 characters
   LLM_API_KEY=your-llm-key
   LLM_MODEL=gpt-6-luna
   DATA_GO_KR_SERVICE_KEY=your-decoded-key
   JUSO_CONFM_KEY=your-juso-key
   DOG_ENCRYPTION_KEY=your-fernet-key   # listings are not accepted without it; see .env.example to create one
   DISCORD_WEBHOOK_DOG=your-webhook-url   # viewing card; with the bot, use its token and channel ID instead
   ```
   `DATABASE_URL` looks like `postgresql://user:password@host:5432/dbname`. Create a `secrets/` folder and put the service account key file there as `sa.json` (git ignores it).

   Create `API_TEST_TOKEN` with this command.
   ```sh
   uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
4. Create the tables. `core` tables are created first, then each agent's tables.
   ```sh
   uv run --env-file .env python -m globee.core.db
   ```
   This also creates the tables where the paused point of a run waiting for approval is saved (LangGraph checkpointer). If your DB was set up earlier, run it once more before starting the server.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- USAGE -->
<a id="usage"></a>
## Usage

Start with these two. Click a title below to open its details.

```sh
uv run --env-file .env uvicorn globee.main:app   # API server. http://localhost:8000/docs
uv run --env-file .env python -m globee.bot      # Discord bot (questions and approval buttons)
```

> They use the real DB, Calendar, Todoist and Discord, so run them only with test accounts.

<details>
<summary><strong>Terminal demo (Jeonse Fraud Detector)</strong></summary>

A terminal demo walks the Jeonse Fraud Detector from intake to approval. **It uses a real DB, calendar and Discord**, so run it only against a test calendar and channel.

```sh
uv run --env-file .env python -m globee.demo "listing text"
```

1. It accepts the text and creates a run. An LLM reads the address and deposit (needs `LLM_API_KEY` and `LLM_MODEL` in `.env`). Monthly-rent listings end as `SKIPPED`. If the deposit, lot number, housing type or exclusive area is missing, the terminal asks one question at a time (you can answer "모르겠어요", I don't know) and checks again with your answers. Run `uv run --env-file .env python -m globee.core.db` first to create the new table. If the address has a lot or building number, the jeonse ratio is estimated from actual trade prices (needs `DATA_GO_KR_SERVICE_KEY` and `JUSO_CONFM_KEY` in `.env`; the first lookup of a district takes about a minute); otherwise, or with too little evidence, the verdict is ⚪. Building use is also checked from the building register: non-housing is 🔴, mixed use or an office building (officetel) is 🟡, and if the use is unknown a 🟢 result is shown as 🟡. The use of the individual unit is not checked.
2. It shows the approval card (reasons, and what will be created on approval) and pauses.
3. Press `y` to create a viewing event with a checklist in the calendar and a viewing card in Discord, and re-check both. If Discord refuses, the event is deleted too. Press `n` to change nothing.
4. It prints the final status, the external IDs it created, and the status changes in the audit log.

Submitting the same text again creates no new run, because that business key was already handled. Only texts whose run ended as `FAILED` run again.

The response's `existing` holds the earlier check (`run_id`, `status`, `checked_at`, `result`); failed and expired ones are checked anew. Re-checking a listing that succeeded only records a new result without an approval card (`status` is `SKIPPED`) and creates no event or Discord card. A rejected listing shows the approval card again. To re-check a succeeded or rejected listing, send `{"listing": "<listing id>", "action": "recheck"}` to the same address.

To delete a submitted listing, send `{"listing": "<listing id>", "action": "delete"}` to `POST /workspaces/{ws}/agents/dog/trigger`. The listing id is the `accepted_id` returned on submit, or the `id` of its record card. The text, questions and check results are deleted together. The approval card, calendar event and Discord card remain. The checkpoint data of its finished runs is deleted right away. Runs in `MANUAL_REQUIRED` keep theirs for a person to check, and run records and audit logs remain. For listings you do not delete, checkpoint data is removed 7 days after the run ends. New listing text is encrypted with `DOG_ENCRYPTION_KEY` and deleted after 7 days; later re-checks use the values already read.

</details>

<details>
<summary><strong>Neighborhood prices</strong></summary>

Give a neighborhood (dong) and a housing type to see sales and new jeonse contracts reported in the last 12 months, with a jeonse ratio compared building by building. Needs `DATABASE_URL`, `DATA_GO_KR_SERVICE_KEY` and `JUSO_CONFM_KEY` in `.env`; run `uv run --env-file .env python -m globee.core.db` first. The first lookup of a district takes about a minute.

```sh
uv run --env-file .env python -m globee.agents.dog 천호동 빌라
```

</details>

<details>
<summary><strong>Mentality Forge</strong></summary>

It sorts out a venting post and makes a to-do "tax bill". On approval it creates tasks due 10 minutes apart, starting from free time in your calendar, and posts the bill to Discord. It creates no calendar event. The automated tests use fake external services, and it has **not been checked against the real services yet.**

`.env` needs `FORGE_ENCRYPTION_KEY`, `FORGE_HMAC_KEY` (see `.env.example` for how to create them), `LLM_API_KEY` and `LLM_MODEL`. Accounts that use the values in `.env` (`LOCAL_OWNER_ID`, `GLOBE_OWNER_IDS`) also need `TODOIST_TOKEN`, `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_CALENDAR_ID` and either the Discord bot (`DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID`) or `DISCORD_WEBHOOK_FORGE`; without them the run fails. Other accounts can use it without connecting anything. Install it with `PUT /workspaces/{ws}/agents/forge`, then send `{"text": "what happened today"}` to `POST /workspaces/{ws}/agents/forge/trigger`. Read the results at `GET /workspaces/{ws}/agents/forge/view`. Chat cards show only the number of blocks, the time and a one-line remark; see the task titles on the web. If another account has not connected Todoist, its tasks stay in the app DB and are deleted 7 days after you check them off.

- The text you submit is deleted within 24 hours. If the server was off, it is deleted when the server starts. It is deleted even while the forge is turned off.
- Results are deleted after 7 days (`report_days`). Results kept as a diary stay until you delete them.
- To keep, unkeep or delete, send `{"report": "<report id>", "action": "keep"}` (`unkeep`, `delete`) to the same `trigger`. Reject a bill that is waiting for approval before deleting it.
- Deleting removes the text, the result and the checkpoint data of its finished runs. Todoist tasks, the Discord bill, run records and audit logs remain. Runs in `MANUAL_REQUIRED` also keep their data.

</details>

<a id="translator"></a>
<details>
<summary><strong>Translator Fairy</strong></summary>

It transcribes audio and video received by email and makes Korean ↔ English subtitles. It runs only with the user's own Gmail and laptop. The API server is not needed, but the Discord bot must be on.

Fill in `GMAIL_OAUTH_FILE`, `HF_TOKEN` and `TRANSLATOR_DIR` in `.env`, install [ffmpeg](https://ffmpeg.org/), then run the commands below. The second one downloads several GB. See the [runbook](docs/runbook.md#번역-요정) (Korean) for details.

```sh
uv run --env-file .env python -m globee.core.db
uv sync --group speech
uv run --env-file .env python -m globee.adapters.google_login
uv run --env-file .env python -m globee.install
uv run --env-file .env --group speech python -m globee.agents.translator   # checks email every 5 minutes while it is on
```

1. It looks through the last 7 days of email for audio and video attachments and Google Drive, Dropbox or Naver large-attachment links, and asks on a Discord card. From the spam folder, it asks only about emails that clearly contain audio or video. Files are downloaded only after you press **시작** (Start).
2. Transcription and speaker separation run on the laptop. One language is translated into the other; if the less-used language makes up 20% or more, you choose Korean, English or both.
3. It polishes the wording and line breaks of the translation in up to 3 rounds.
4. It writes the original (`…_원문`) and the translation (`…_번역`), each as `.srt` and `.txt`. All files share the same numbers and times. The `.srt` goes into subtitle software; the `.txt` is for reading, with `[❓ issue]` next to the number of each subtitle a person should check.

- **Audio never leaves the laptop, but the transcript is sent to OpenAI for translation.** Check your client's terms before taking a job.
- Client addresses, email subjects and file names are not kept in the shared DB. If you set `DISCORD_CHANNEL_ID_TRANSLATOR`, they appear on the cards and stay in Discord, so use a channel only you can see.
- Gmail and Google Drive access is read-only. It never replies to clients or sends them results.
- Finished steps are saved, so it continues after a stop or failure. Work folders are deleted 30 days after a job ends, while the program is running, so move any subtitles you want to keep.
- To use a graphics card on Windows, you need NVIDIA driver 580 or later.

</details>

<details>
<summary><strong>Start Keycloak and Phoenix (optional)</strong></summary>

A login server (Keycloak) and an LLM usage dashboard (Phoenix) for your own machine only. The agents work without them. Start Docker first, then run:

```sh
docker compose -f infra/compose.yml up -d    # start
docker compose -f infra/compose.yml stop     # stop; data is kept
```

With Podman, use `uvx podman-compose` instead of `docker compose`.

| Screen | Address | Value for `.env` |
| --- | --- | --- |
| Keycloak admin (`admin` / `admin`, development only) | http://localhost:8080 | `KEYCLOAK_ISSUER=http://localhost:8080/realms/globee` |
| Phoenix | http://localhost:6006 | `PHOENIX_COLLECTOR_ENDPOINT=http://localhost:6006` |

Only the model, token counts, duration, outcome, and run ID are sent to Phoenix. Text, images, and answers are not. For now only LLM calls made by the API server are recorded, not those from the Discord bot or the terminal demo.

</details>

<a id="api"></a>
<details>
<summary><strong>API server and Discord bot</strong></summary>

This is the API the web UI will call. When `KEYCLOAK_ISSUER` is set, only access tokens issued by Keycloak are accepted (the test token does not work). When `SUPABASE_URL` is set, only access tokens issued by Supabase are accepted and anonymous sign-in tokens are refused (the project must use asymmetric signing keys; the server does not start if both are set). With neither, login uses a single test token, and whoever holds it is treated as the demo user. A sample Keycloak setup is in `infra/keycloak/globee-realm.json`; starting Keycloak as above imports it. Its `demo` account has no password: in the Keycloak admin console, pick the `globee` realm and set one under Users → `demo` → Credentials before logging in.

Calendar, Todoist and Discord are connected per globe. The server needs `CONNECTION_ENCRYPTION_KEY`, only the globe owner can connect or disconnect, and stored values never appear in any response.

- **Discord:** enter a webhook URL.
- **Todoist:** enter a token; it is checked with Todoist before saving. Without a project, the Inbox is used.
- **Google Calendar:** share your calendar with the service account shown, create an event titled with the given code, then enter the calendar ID. This proves the calendar is yours.

Only the accounts in `LOCAL_OWNER_ID` and `GLOBE_OWNER_IDS` use the values in `.env`. Everyone else can use the app without connecting anything; events and tasks are saved inside it.

Start the Discord bot (questions and approval buttons) with `uv run --env-file .env python -m globee.bot`. If `DISCORD_BOT_TOKEN` is set but the bot is not running, approval requests for the bot's globe (including the Jeonse Fraud Detector) are not sent through webhooks either.

With `DISCORD_BOT_TOKEN` and `DISCORD_CHANNEL_ID` set, notices and posts made after approval (event cards, recipes, forge bills) also appear in that channel under the bot's name, and no webhook URL is needed. Give the bot **View Channel, Send Messages and Read Message History** there; without history it cannot verify what it posted. If either value is missing, webhooks are used as before. The API server sends the notices; cards and buttons appear only while the bot is running.

The bot's `/매물` (listing; visit time optional) and `/일기` (diary) open an input box right away, so the text does not stay in the channel. `/시세` shows recent reported trades for a neighborhood and housing type to you only, and is not used to judge listings. The Jeonse Fraud Detector runs only while the API server is on. The forge is installed in the bot's globe only when `FORGE_ENCRYPTION_KEY` is set.

To give agents their own channels, add `DISCORD_CHANNEL_ID_<AGENT>` (`DOG`, `FRIDGE`, `CALENDAR`, `WORKOUT`, `TRANSLATOR`). `organizer` shares the `CALENDAR` channel and `forge` always uses `DISCORD_CHANNEL_ID`. That agent's cards, notices and results go to its channel; agents without one use `DISCORD_CHANNEL_ID`. Commands, buttons and plain-word requests work in any listed channel, and the bot needs the permissions above in each. Posts already made are checked, edited and deleted in the channel where they were posted. Restart the server and the bot after changing `.env`.

In `DISCORD_CHANNEL_ID` and the channels listed above you can also ask in plain words without `@` (add an event, note a receipt, pick dinner, check a listing). Turn on Bot → **Message Content Intent** in the Discord developer portal; without it the bot starts with only this feature off. Only messages from the people in `DISCORD_APPROVER_ID` are read. During development you may list several IDs separated by commas; everyone listed sees and approves the same data (the owner's events, to-dos and records). **Every message you write in those channels is sent to OpenAI to pick the task, so do not write diaries or other private notes there.** Use `/쓰기` for long listings and `/영수증` for receipt photos.

```sh
uv run --env-file .env uvicorn globee.main:app
```

Press `Ctrl+C` to stop it. The first time you use the API, call `POST /workspaces` (`{"name": "home"}`) → `PUT /workspaces/{ws}/agents/dog` → `POST /workspaces/{ws}/agents/dog/trigger` (`{"text": "listing text"}`).

While the server is up, each agent runs on its own schedule (Seoul time), and expired approvals and stale runs are cleaned up every 5 minutes. **The Jeonse Fraud Detector runs within 5 minutes of a submission, using the real DB, calendar and Discord.**

Once the server is running, you can try the API at http://localhost:8000/docs. Requests need an `Authorization: Bearer <token>` header. Click **Authorize** at the top right. When `KEYCLOAK_ISSUER` is set, check that `client_id` is `globee-web` (leave `client_secret` empty), click Authorize, and log in on Keycloak. When `SUPABASE_URL` is set, enter a Supabase access token; with neither, enter the value of `API_TEST_TOKEN`.

A Keycloak that has already been started does not import the realm file again. When the file changes, edit Valid redirect URIs and Web origins of `globee-web` in the admin console (brute force detection is under Realm settings → Security defenses).

| Path | Description |
| --- | --- |
| `GET /workspaces` | My globes |
| `POST /workspaces` | Create a globe (name) |
| `GET /workspaces/{ws}/agents` | Installed agents, settings and affinity (`affinity.score` 0-100, `last_active_at`, times worked together `together`) |
| `PUT /workspaces/{ws}/agents/{name}` | Install an agent |
| `PATCH /workspaces/{ws}/agents/{name}` | Change settings, turn on or off |
| `POST /workspaces/{ws}/agents/{name}/trigger` | Accept user input |
| `GET /workspaces/{ws}/agents/{name}/questions` | The agent's current questions (answer via trigger) |
| `GET /workspaces/{ws}/agents/{name}/view` | Read-only view provided by the agent |
| `DELETE /workspaces/{ws}/agents/{name}/data` | Erase the data that agent collected; 409 while work is in progress |
| `GET /workspaces/{ws}/runs` | Runs, filterable by status and agent, paged with `offset` |
| `GET /workspaces/{ws}/counts` | Row counts of `runs`, `approvals`, `outbox` and `audit` for this globe |
| `GET /workspaces/{ws}/memos?scope=` | Memos (`team` or `mine`), newest first |
| `POST /workspaces/{ws}/memos` | Add a memo (`text` up to 200 characters, `color`, `scope`), up to 60 per scope |
| `DELETE /workspaces/{ws}/memos/{memo_id}` | Remove a memo |
| `GET /workspaces/{ws}/snacks` | Snacks left, one per thing that raised affinity |
| `POST /workspaces/{ws}/agents/{name}/snack` | Give one snack to raise that agent's affinity |
| `GET /workspaces/{ws}/keeps` | When each keepsake was received |
| `GET /workspaces/{ws}/connections` | Names of connected apps, never their values |
| `PUT`, `DELETE /workspaces/{ws}/connections/{service}` | Connect or disconnect `discord`, `todoist` or `google_calendar` |
| `GET /workspaces/{ws}/connections/google_calendar/code` | The account to share the calendar with, and the proof code |
| `GET`, `PATCH /workspaces/{ws}/agents/forge/todos` | List and check off tasks saved in the app (`PATCH` takes `/{todo_id}`) |
| `GET`, `PUT /workspaces/{ws}/visiting` | Allow visits; today's and total visit counts |
| `GET`, `POST /workspaces/{ws}/invite` | See the invite code, or make a new one (the old one stops working) |
| `GET /visit/{code}` | Visit a globe: its name and the agents turned on, nothing else |
| `POST /visit/{code}/guestbook` | Sign the guestbook (200 characters) |
| `GET`, `DELETE /workspaces/{ws}/guestbook` | Read my guestbook, delete an entry (`DELETE` takes `/{entry_id}`) |
| `GET /workspaces/{ws}/overview` | Your to-dos (approvals, questions, failures), agent state, snacks, last 10 records |
| `GET /workspaces/{ws}/agents/{name}/overview` | That agent's status lines (same as Discord `/현황`) |
| `GET /workspaces/{ws}/records` | Record cards from all agents, newest first |
| `POST /workspaces/{ws}/chat` | Ask in plain words (`text` up to 4,000 characters). See below |
| `GET /runs/{run_id}` | Run details and audit log |
| `POST /runs/{run_id}/retry` | Run a failed, rolled back or expired run again (needs a new approval) |
| `GET /approvals/{run_id}` | Approval card |
| `POST /approvals/{run_id}/decision` | Approve or reject, with an optional `choice` |
| `/admin/...` | Failed runs, settings and their history; only for accounts in `ADMIN_IDS` |

The workout and body log APIs are described in the [Workout Agent docs](src/globee/agents/workout/README.md) (Korean).

It returns 401 for a missing or wrong token, 403 if the globe is not yours, and 409 for an approval that was already decided.

With chat, an LLM picks which agent your text is for.

```json
POST /workspaces/{ws}/chat   {"text": "what should I have for dinner"}
{"status": "accepted", "agent": "fridge", "job": "저녁 메뉴 정하기", "accepted_id": "…"}
```

`status` is `accepted`, `sleeping` (that agent is off, so nothing was accepted; turn it on with `PATCH` and send again), `none` (not a request, or unclear) or `several` (two or more requests). For `none` and `several`, `agent`, `job` and `accepted_id` are `null`. When `accepted` text is a listing already submitted, `existing` is included as with `trigger`. It returns 503 (`CHAT_UNAVAILABLE`) if the LLM cannot be called and 422 if the agent refuses the text.

</details>

<details>
<summary><strong>Deploy to a server</strong></summary>

Scripts for a single server (Ubuntu 24.04) with Caddy and systemd are in [infra/deploy](infra/deploy). Server addresses and keys are never kept in the repo.

```sh
sudo bash infra/deploy/setup.sh <domain>                              # once, on the server
bash infra/deploy/deploy-from-pc.sh <server IP> <.pem path> [domain]  # from your computer, sends the current commit
```

1. `setup.sh` prepares Caddy, uv and the service. Then fill in `/etc/globee/globee.env` on the server and put the service account file at `/etc/globee/sa.json`.
2. `deploy-from-pc.sh` stops if you have uncommitted changes. On the server it switches the code, creates tables, turns on row-level security (RLS) for every table and restarts.
3. It finishes by checking that a request without a token returns 401.

- Use a separate database for deployment, not the team's shared one.
- Apply listing encryption (`007_dog_secure.sql`) only after everyone using that DB has the new code and `DOG_ENCRYPTION_KEY` ([runbook](docs/runbook.md), Korean).
- The API docs (`/docs`) cannot be opened from outside. The root address redirects to `/house/`, which is empty until the UI code is in the repo.
- The Translator Fairy runs only on a laptop, not on the server.

</details>

### Web UI

The [demo at the top](#demo) is the Globee House web UI. Its code is not merged into `dev` yet, so you cannot run it from this repo. The workout log page is at http://localhost:8000/workout once the API server is running.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- TESTING -->
<a id="testing"></a>
## Tests and Scenarios

Run the same checks as CI locally.

```sh
uv run ruff check src tests
uv run ruff format --check src tests
uv run lint-imports                 # agents do not import each other; dependency direction
uv run --env-file .env pytest       # DB tests are skipped without DATABASE_URL
```

Each DB test creates a temporary schema and rolls everything back at the end, so existing data is untouched. CI never calls the real Calendar, Todoist or Discord.

Each agent proves approval, duplicate handling and recovery with these scenarios.

| ID | Test | Expected result |
| --- | --- | --- |
| T1 | Normal → approve | SUCCEEDED, created items confirmed by re-reading |
| T2 | Normal → reject | REJECTED, no external change |
| T3 | Invalid input / broken LLM output | FAILED after retries, no writes |
| T4 | Same work received again | No new run, no duplicates |
| T5 | Same approval resent / unauthorized approval | Both refused |
| T6 | External API error or timeout | Limited retries; writes are checked before deciding |
| T7 | First write succeeds, second write fails | First one undone and re-checked, COMPENSATED |
| T8 | Undo also fails | MANUAL_REQUIRED, remaining external IDs and recovery steps recorded |

Expected results, and which calls are real or injected errors, are in [docs/test-plan.md](docs/test-plan.md) (Korean). The automated tests are in the files below; they use fake external services and do not replace real evidence.

* Jeonse Fraud Detector: `tests/agents/dog/test_scenarios.py`
* Mentality Forge: `tests/agents/forge/test_scenarios.py`
* Calendar Fairy flow: `tests/integration/test_fairies_scenarios.py`

The Translator Fairy writes nothing outside, so instead of T1–T8 its flow from finding email to saving subtitles is tested in `tests/agents/translator/`.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- ROADMAP -->
<a id="roadmap"></a>
## Roadmap

- [x] Topic and concept (Globee + personal agents)
- [x] Architecture and agent contract
- [x] CI (Ruff, import direction check, pytest, Gitleaks)
- [ ] core
    - [x] Contract, state transitions, error types
    - [x] Minimal runner, wait for approval and resume
    - [x] Compensation runner
    - [x] Notifications (outbox)
    - [ ] Audit log export
    - [x] Scheduler, automatic approval expiry
    - [x] Web API, per-globe permissions (test token)
    - [x] Login token check (Keycloak, Supabase)
    - [x] Outside app connections, use without connections
    - [x] Invite codes and guestbook, erase my data, admin API
    - [ ] Web login screen
    - [x] Postgres checkpointer for recovery after restart
- [x] Agents: Calendar Fairy, Workout, Fridge Keeper, Meetup Course Manager, Mentality Forge, Jeonse Fraud Detector, Translator Fairy
- [x] Discord bot: questions, approval buttons, commands
- [ ] T1–T8 for each agent with real services
- [ ] Translator Fairy: measure processing time and corrected subtitles on real jobs
- [ ] Web (Globee House)
    - [x] 3D room, approval card, dashboard and visiting screens, with a sample-data demo
    - [ ] Merge into `dev` and check with real services
- [ ] Next agent: Project Reviver

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- PROJECT STRUCTURE -->
<a id="project-structure"></a>
## Project Structure

```text
├── src/globee/
│   ├── core/          # contract, states, runner, store, DB and models (SQLAlchemy), API, logging, scheduler, outbox
│   ├── agents/        # agent code; each owner edits only their folder (calendar/, dog/, forge/, fridge/, organizer/, translator/, workout/)
│   ├── adapters/      # external tool connections (google_calendar.py, llm.py, todoist.py, discord.py ...)
│   ├── bot/           # Discord bot (python -m globee.bot)
│   ├── web/           # workout log page (/workout)
│   ├── main.py        # API server (uvicorn globee.main:app)
│   ├── install.py     # sets up the bot's globe and fairies
│   └── demo.py        # terminal demo
├── infra/             # Keycloak and Phoenix setup, server deployment scripts (deploy/)
├── tests/             # core/, adapters/, agents/{name}/, bot/, integration/
├── docs/              # architecture, test plan, runbook ...
├── evals/             # LLM evaluation for the Jeonse Fraud Detector
└── images/            # README images and demo GIF
```

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- CONTRIBUTING -->
<a id="contributing"></a>
## Contributing

1. Open an issue and get its number.
2. Branch from `dev` (`git switch -c feat/23-dog-graph dev`).
3. Commit (`git commit -m "feat(dog): add first detector graph"`).
4. Push and open a PR into `dev`. `dev` only accepts changes through PRs.
5. When CI passes, the author merges their own PR.

* Edit agent code only inside your own `src/globee/agents/{name}/` folder.
* PRs that change `core/` must pass the FakeAgent tests.
* Never commit keys, tokens, `.env` or real personal data. Gitleaks in CI scans the commit history for keys.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- TEAM -->
<a id="team"></a>
## Team

| Name | Agents |
| --- | --- |
| Myungji Lee | Workout Agent |
| Justine Won | Calendar Fairy, Fridge Keeper, Meetup Course Manager, Translator Fairy |
| Seungju Lee | Jeonse Fraud Detector, Project Reviver, Mentality Forge |

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- ACKNOWLEDGMENTS -->
<a id="acknowledgments"></a>
## Acknowledgments

* [HOUSE-SAFE-PRJ](https://github.com/Jyundev/HOUSE-SAFE-PRJ): referenced for jeonse fraud checks and data sources. No code was copied.
* [Public Data Portal](https://www.data.go.kr): Korean Ministry of Land, Infrastructure and Transport transaction data
* [Open-Meteo](https://open-meteo.com) (CC BY 4.0): weather data for the Workout Agent
* [Cohere Transcribe 2](https://huggingface.co/CohereLabs/cohere-transcribe-2.0): transcription for the Translator Fairy
* [pyannote community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) (CC BY 4.0): speaker separation for the Translator Fairy
* [Three.js](https://threejs.org/): Globee House 3D UI
* [Best-README-Template](https://github.com/othneildrew/Best-README-Template)
* [Shields.io](https://shields.io)

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- COPYRIGHT -->
<a id="copyright"></a>
## Copyright

© 2026 Team Globee (Seungju Lee, Justine Won, Myungji Lee). All rights reserved.

The code, characters, images and 3D models of Globee House may not be copied, modified, distributed or used commercially without permission from the copyright holders. Third-party libraries, fonts, audio and other materials included in this repository remain under their original authors' licenses.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- MARKDOWN LINKS & IMAGES -->
[contributors-shield]: https://img.shields.io/github/contributors/eeseuju/my-home.svg?style=for-the-badge
[contributors-url]: https://github.com/eeseuju/my-home/graphs/contributors
[issues-shield]: https://img.shields.io/github/issues/eeseuju/my-home.svg?style=for-the-badge
[issues-url]: https://github.com/eeseuju/my-home/issues
[Python-badge]: https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white
[Python-url]: https://www.python.org/
[LangGraph-badge]: https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge&logo=langchain&logoColor=white
[LangGraph-url]: https://langchain-ai.github.io/langgraph/
[Postgres-badge]: https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white
[Postgres-url]: https://www.postgresql.org/
[FastAPI-badge]: https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white
[FastAPI-url]: https://fastapi.tiangolo.com/
[Three-badge]: https://img.shields.io/badge/Three.js-000000?style=for-the-badge&logo=threedotjs&logoColor=white
[Three-url]: https://threejs.org/
