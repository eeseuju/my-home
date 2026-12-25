<a id="readme-top"></a>

<p align="right"><a href="README.md">한국어</a> | <strong>English</strong></p>

[![Contributors][contributors-shield]][contributors-url]
[![Issues][issues-shield]][issues-url]
[![License][license-shield]][license-url]

<br />
<div align="center">
  <a href="https://github.com/mjlee0914/my-home">
    <img src="images/logo.png" alt="Globee logo" width="96" height="96">
  </a>

  <h1 align="center">🔮 Globee</h1>

  <p align="center">
    A personal lifestyle manager where fairies inside snow globes take care of your everyday chores.
    <br />
    Each fairy (agent) prepares the work, and always asks a person before changing anything outside.
    <br />
    <br />
    <a href="docs/architecture.md"><strong>Architecture docs (Korean) »</strong></a>
    <br />
    <br />
    <a href="#usage">Run the demo</a>
    &middot;
    <a href="https://github.com/mjlee0914/my-home/issues/new?labels=bug">Report Bug</a>
    &middot;
    <a href="https://github.com/mjlee0914/my-home/issues/new?labels=enhancement">Request Feature</a>
  </p>
</div>

<details>
  <summary>Table of Contents</summary>
  <ol>
    <li>
      <a href="#about-the-project">About The Project</a>
      <ul>
        <li><a href="#agents">Agents</a></li>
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
    <li><a href="#license">License</a></li>
    <li><a href="#acknowledgments">Acknowledgments</a></li>
  </ol>
</details>



<!-- ABOUT THE PROJECT -->
<a id="about-the-project"></a>
## About The Project

[![Prototype screen][product-screenshot]](images/main.png)

> 🚧 **Draft:** This screen is an early prototype from the previous concept ("Our House"). It will be replaced by a 3D snow globe view.

Everyday chores are scattered across many apps. Checking a single jeonse listing means jumping between a price site, a notepad and a calendar; expiry dates in the fridge live only in your memory; and a new workout habit rarely survives past day three.

**Globee** hands these chores to fairies inside snow globes. You keep one globe per living space, such as home or work, and install the agents you need inside it.

| On screen | In code | Meaning |
| --- | --- | --- |
| Snow globe | `Workspace` | A space such as home or work |
| Agent type | `Agent` | Code that implements the contract. Written once |
| Fairy in a globe | `AgentInstallation` | An agent installed in a specific globe, with its settings |

* **Agents we actually use:** Each teammate builds agents for their own daily life.
* **The platform owns shared features:** Approval, notifications, audit logs and rollback come from `core`. An agent only has to follow the contract to plug in.
* **Knows when to stop:** It pauses before external changes, undoes what it already changed when something fails midway, and hands over to a person when it cannot undo.
* **Personal:** One globe is used by one person only.

<a id="agents"></a>
### Agents

| Phase | Agent | Code name | Owner | When it runs | External tools |
| --- | --- | --- | --- | --- | --- |
| 1 | Jeonse Fraud Detector | `dog` | Seungju Lee | 5-minute schedule after a listing is submitted | Public data (read), Google Calendar, Todoist |
| 1 | [Workout Agent](src/globee/agents/workout/README.md) | `workout` | Myungji Lee | Daily at 06:30 | Open-Meteo (read), Google Calendar, messenger (tested with Discord) |
| 1 | Fridge Keeper | `fridge` | Justine Won | Recipe suggestion around 18:00, items near expiry | TBD |
| 2 | Meetup Course Manager | TBD | Justine Won | TBD | TBD |
| 2 | Project Reviver | `reviver` | Seungju Lee | Daily at 09:00 or on demand | GitHub, Linear, Discord (draft) |
| 2 | Mentality Forge | `forge` | Seungju Lee | When a post is submitted on the web | Todoist, Google Calendar, Discord (draft) |

> We do not pick a single representative use case. In the presentation, each agent briefly shows its own flow. Each agent's README holds its detailed design.

<a id="current-status"></a>
### Current Status

| Item | Status |
| --- | --- |
| Architecture and agent contract design | ✅ [docs/architecture.md](docs/architecture.md) |
| core: contract, state transitions, error types | ✅ Done |
| core: minimal runner (intake, business-key dedup, wait for approval and resume, re-check after execution) | ✅ Done |
| Shared Neon tables and migrate, SQLAlchemy 2.0 models | ✅ Done |
| core: web API (globe list, intake, run list, approval card, approval decision) | ✅ Done (login with one test token when Keycloak is not set up; 403 if you do not own the globe) |
| Google Calendar adapter | ✅ Done |
| CI (Ruff, import direction check, pytest with coverage, Gitleaks) | ✅ Done |
| Jeonse Fraud Detector (read listing → jeonse ratio from actual trade prices → approval → calendar event and Todoist task) | 🚧 In progress |
| Workout Agent | 🚧 Design done, not implemented |
| Fridge Keeper | ⏳ Planned |
| core: automatic undo (in reverse order after a mid-run rejection), stale-run cleanup function | ✅ Done |
| core: scheduler (scheduled runs, automatic approval expiry, stale-run cleanup) | ✅ Done (runs while the API server is up) |
| core: login token check (Keycloak) | ✅ Done (active when `KEYCLOAK_ISSUER` is set) |
| adapters: LLM usage records (Phoenix) | ✅ Done (active when `PHOENIX_COLLECTOR_ENDPOINT` is set) |
| core: notifications (outbox → Discord, quiet hours, up to 3 tries) | ✅ Done (runs while the API server is up) |
| Web (3D globe, approval inbox, dashboard) | ⏳ Planned (only previous-concept prototype screens exist) |
| T1–T8 scenario tests | 🚧 Automated for the Jeonse Fraud Detector only (fake external services). No real-service evidence yet |

<a id="built-with"></a>
### Built With

* [![Python][Python-badge]][Python-url] 3.13, [uv](https://docs.astral.sh/uv/)
* [![LangGraph][LangGraph-badge]][LangGraph-url]
* [![FastAPI][FastAPI-badge]][FastAPI-url]
* [![PostgreSQL][Postgres-badge]][Postgres-url] [Neon](https://neon.tech), [SQLAlchemy 2.0](https://docs.sqlalchemy.org/) (driver: psycopg)
* [Pydantic](https://docs.pydantic.dev/): validation of settings and LLM output
* Planned: [![React][React-badge]][React-url] [![Three.js][Three-badge]][Three-url] [React Three Fiber](https://r3f.docs.pmnd.rs/), Keycloak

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
    A1["dog"]
    A2["workout"]
    A3["fridge"]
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

Every agent works in the same order.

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
| Jeonse Fraud Detector | Public Data Portal (MOLIT transaction prices, etc.) | Google Calendar viewing event, Todoist pre-contract tasks |
| Workout Agent | Open-Meteo weather | Google Calendar workout event, messenger routine card |
| Fridge Keeper | TBD | TBD |

* **Notifications are not business messages.** Approval requests and result notices sent through Discord webhooks are not undone and do not count as external tools. Business results posted after approval, such as the Workout Agent's routine card, are `Action`s and can be rolled back.
* **One shared service account for calendars.** Invite the service account email to your own calendar, and keep the real calendar ID only in `.env`. In a shared calendar, titles start with a tag such as `[전세]` or `[운동]`.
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
* **LLM:** At most 3 calls per run, with output validated by a schema. External text and LLM output are not trusted; only allowed tools and targets run.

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
   git clone https://github.com/mjlee0914/my-home.git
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
   Just starting the API server needs only `DATABASE_URL` and `API_TEST_TOKEN`. To run the Jeonse Fraud Detector all the way through, in the demo or the server, replace all of the values below with real ones; if one is missing the run can end as `FAILED`. The Discord values are only needed for notifications.
   ```env
   DATABASE_URL=your-neon-url
   GOOGLE_SERVICE_ACCOUNT_FILE=./secrets/sa.json
   GOOGLE_CALENDAR_ID=xxxx@group.calendar.google.com
   API_TEST_TOKEN=your-test-token   # only for the API server without Keycloak; at least 32 characters
   LLM_API_KEY=your-llm-key
   LLM_MODEL=gpt-6-luna
   DATA_GO_KR_SERVICE_KEY=your-decoded-key
   JUSO_CONFM_KEY=your-juso-key
   TODOIST_TOKEN=your-token   # remove this line if you do not use Todoist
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

### Terminal demo

A terminal demo walks the Jeonse Fraud Detector from intake to approval. **It uses a real DB, calendar and Todoist**, so run it only against a test calendar and project.

```sh
uv run --env-file .env python -m globee.demo "listing text"
```

1. It accepts the text and creates a run. An LLM reads the address and deposit (needs `LLM_API_KEY` and `LLM_MODEL` in `.env`). Monthly-rent listings end as `SKIPPED`. If the deposit, lot number, housing type or exclusive area is missing, the terminal asks one question at a time (you can answer "모르겠어요", I don't know) and checks again with your answers. Run `uv run --env-file .env python -m globee.core.db` first to create the new table. If the address has a lot or building number, the jeonse ratio is estimated from actual trade prices (needs `DATA_GO_KR_SERVICE_KEY` and `JUSO_CONFM_KEY` in `.env`; the first lookup of a district takes about a minute); otherwise, or with too little evidence, the verdict is ⚪. Building use is also checked from the building register: non-housing is 🔴, mixed use or an office building (officetel) is 🟡, and if the use is unknown a 🟢 result is shown as 🟡. The use of the individual unit is not checked.
2. It shows the approval card (reasons, and what will be created on approval) and pauses.
3. Press `y` to create a viewing event in the calendar and a checklist task in Todoist (without `TODOIST_TOKEN` in `.env`, only the event is created) and re-check both. If the task is rejected, the event is deleted too. Press `n` to change nothing.
4. It prints the final status, the external IDs it created, and the status changes in the audit log.

Submitting the same text again creates no new run, because that business key was already handled.

To delete a submitted listing, send `{"listing": "<listing id>", "action": "delete"}` to `POST /workspaces/{ws}/agents/dog/trigger`. The listing id is the `accepted_id` returned on submit, or the `id` of its record card. The text, questions and check results are deleted together. The approval card, calendar event and Todoist task remain. The checkpoint data of its finished runs is deleted right away. Runs in `MANUAL_REQUIRED` keep theirs for a person to check, and run records and audit logs remain. For listings you do not delete, checkpoint data is removed 7 days after the run ends.

### Neighborhood prices

Give a neighborhood (dong) and a housing type to see sales and new jeonse contracts reported in the last 12 months, with a jeonse ratio compared building by building. Needs `DATABASE_URL`, `DATA_GO_KR_SERVICE_KEY` and `JUSO_CONFM_KEY` in `.env`; run `uv run --env-file .env python -m globee.core.db` first. The first lookup of a district takes about a minute.

```sh
uv run --env-file .env python -m globee.agents.dog 천호동 빌라
```

### Mentality Forge

It sorts out a venting post and makes a to-do "tax bill". The automated tests use fake external services, and it has **not been checked against the real services yet.**

`.env` needs `FORGE_ENCRYPTION_KEY`, `FORGE_HMAC_KEY` (see `.env.example` for how to create them), `LLM_API_KEY`, `LLM_MODEL`, `TODOIST_TOKEN`, `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_CALENDAR_ID` and either the Discord bot (`DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID`) or `DISCORD_WEBHOOK_FORGE`. Install it with `PUT /workspaces/{ws}/agents/forge`, then send `{"text": "what happened today"}` to `POST /workspaces/{ws}/agents/forge/trigger`. Read the results at `GET /workspaces/{ws}/agents/forge/view`. Chat cards show only the number of blocks and the times; see the task titles on the web.

- The text you submit is deleted within 24 hours. If the server was off, it is deleted when the server starts. It is deleted even while the forge is turned off.
- Results are deleted after 7 days (`report_days`). Results kept as a diary stay until you delete them.
- To keep, unkeep or delete, send `{"report": "<report id>", "action": "keep"}` (`unkeep`, `delete`) to the same `trigger`. Reject a bill that is waiting for approval before deleting it.
- Deleting removes the text, the result and the checkpoint data of its finished runs. Calendar events, Todoist tasks, run records and audit logs remain. Runs in `MANUAL_REQUIRED` also keep their data.

### Start Keycloak and Phoenix (optional)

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

### API server

This is the API the web UI will call. When `KEYCLOAK_ISSUER` is set, only access tokens issued by Keycloak are accepted (the test token does not work). Otherwise login uses a single test token, and whoever holds it is treated as the demo user. A sample Keycloak setup is in `infra/keycloak/globee-realm.json`; starting Keycloak as above imports it. Its `demo` account has no password: in the Keycloak admin console, pick the `globee` realm and set one under Users → `demo` → Credentials before logging in.

For now the server has only one Calendar, Todoist, and Discord connection each, so create a login account for the owner only. Per-user connections do not exist yet.

Start the Discord bot (questions and approval buttons) with `uv run --env-file .env python -m globee.bot`. If `DISCORD_BOT_TOKEN` is set but the bot is not running, approval requests for the bot's globe (including the Jeonse Scam Detector) are not sent through webhooks either.

With `DISCORD_BOT_TOKEN` and `DISCORD_CHANNEL_ID` set, notices and posts made after approval (event cards, recipes, forge bills) also appear in that channel under the bot's name, and no webhook URL is needed. Give the bot **View Channel, Send Messages and Read Message History** there; without history it cannot verify what it posted. If either value is missing, webhooks are used as before. The API server sends the notices; cards and buttons appear only while the bot is running.

The bot's `/매물` (listing; visit time optional) and `/일기` (diary) open an input box right away, so the text does not stay in the channel. `/시세` shows recent reported trades for a neighborhood and housing type to you only, and is not used to judge listings. The Jeonse Scam Detector runs only while the API server is on. The forge is installed in the bot's globe only when `FORGE_ENCRYPTION_KEY` is set.

In the `DISCORD_CHANNEL_ID` channel you can also ask in plain words without `@` (add an event, note a receipt, pick dinner, check a listing). Turn on Bot → **Message Content Intent** in the Discord developer portal; without it the bot starts with only this feature off. Only messages from the people in `DISCORD_APPROVER_ID` are read. During development you may list several IDs separated by commas; everyone listed sees and approves the same data (the owner's events, to-dos and records). **Every message you write in that channel is sent to OpenAI to pick the task, so do not write diaries or other private notes there.** Use `/쓰기` for long listings and `/영수증` for receipt photos.

```sh
uv run --env-file .env uvicorn globee.main:app
```

Press `Ctrl+C` to stop it. The first time you use the API, call `POST /workspaces` (`{"name": "home"}`) → `PUT /workspaces/{ws}/agents/dog` → `POST /workspaces/{ws}/agents/dog/trigger` (`{"text": "listing text"}`).

While the server is up, each agent runs on its own schedule (Seoul time), and expired approvals and stale runs are cleaned up every 5 minutes. **The Jeonse Fraud Detector runs within 5 minutes of a submission, using the real DB, calendar and Todoist.**

Once the server is running, you can try the API at http://localhost:8000/docs. Requests need an `Authorization: Bearer <token>` header. Click **Authorize** at the top right. When `KEYCLOAK_ISSUER` is set, check that `client_id` is `globee-web` (leave `client_secret` empty), click Authorize, and log in on Keycloak. Otherwise enter the value of `API_TEST_TOKEN`.

A Keycloak that has already been started does not import the realm file again. When the file changes, edit Valid redirect URIs and Web origins of `globee-web` in the admin console (brute force detection is under Realm settings → Security defenses).

| Path | Description |
| --- | --- |
| `GET /workspaces` | My globes |
| `POST /workspaces` | Create a globe (name) |
| `GET /workspaces/{ws}/agents` | Installed agents, settings and affinity (`affinity.score` 0-100, `last_active_at`) |
| `PUT /workspaces/{ws}/agents/{name}` | Install an agent |
| `PATCH /workspaces/{ws}/agents/{name}` | Change settings, turn on or off |
| `POST /workspaces/{ws}/agents/{name}/trigger` | Accept user input |
| `GET /workspaces/{ws}/agents/{name}/questions` | The agent's current questions (answer via trigger) |
| `GET /workspaces/{ws}/agents/{name}/view` | Read-only view provided by the agent |
| `GET /workspaces/{ws}/runs` | Runs, filterable by status and agent |
| `GET /workspaces/{ws}/counts` | Row counts of `runs`, `approvals`, `outbox` and `audit` for this globe |
| `GET /workspaces/{ws}/memos?scope=` | Memos (`team` or `mine`), newest first |
| `POST /workspaces/{ws}/memos` | Add a memo (`text` up to 200 characters, `color`, `scope`), up to 60 per scope |
| `DELETE /workspaces/{ws}/memos/{memo_id}` | Remove a memo |
| `GET /workspaces/{ws}/snacks` | Snacks left, one per thing that raised affinity |
| `POST /workspaces/{ws}/agents/{name}/snack` | Give one snack to raise that agent's affinity |
| `GET /workspaces/{ws}/overview` | Your to-dos (approvals, questions, failures), agent state, snacks, last 10 records |
| `GET /workspaces/{ws}/agents/{name}/overview` | That agent's status lines (same as Discord `/현황`) |
| `GET /workspaces/{ws}/records` | Record cards from all agents, newest first |
| `GET /runs/{run_id}` | Run details and audit log |
| `POST /runs/{run_id}/retry` | Run a failed, rolled back or expired run again (needs a new approval) |
| `GET /approvals/{run_id}` | Approval card |
| `POST /approvals/{run_id}/decision` | Approve or reject, with an optional `choice` |

It returns 401 for a missing or wrong token, 403 if the globe is not yours, and 409 for an approval that was already decided.

### Web UI

The web UI is in progress. Below are prototype screens from the previous concept.

| Main | Jeonse Fraud Detector | Fridge Keeper | Workout |
| --- | --- | --- | --- |
| ![Main](images/main.png) | ![Jeonse Fraud Detector](images/dog.png) | ![Fridge Keeper](images/fridge.png) | ![Workout](images/workout.png) |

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

Results, marked as real calls or injected errors, will be recorded in `tests/scenarios/RESULTS.md`. The automated tests for the Jeonse Fraud Detector are in `tests/agents/dog/test_scenarios.py`; they use fake external services and do not replace real evidence.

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
    - [x] Login token check (Keycloak)
    - [ ] Web login screen
    - [x] Postgres checkpointer for recovery after restart
- [ ] Phase 1 agents: Jeonse Fraud Detector, Workout, Fridge Keeper + T1–T8 each
- [ ] Web: 3D globe, approval inbox, dashboard
- [ ] Phase 2 agents: Meetup Course Manager, Project Reviver, Mentality Forge

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- PROJECT STRUCTURE -->
<a id="project-structure"></a>
## Project Structure

```text
├── src/globee/
│   ├── core/          # contract, states, runner, store, DB and models (SQLAlchemy), API, logging, scheduler, outbox
│   ├── agents/        # agent code; each owner edits only their folder (dog/, fridge/, forge/, workout/ ...)
│   ├── adapters/      # external tool connections (google_calendar.py, llm.py, todoist.py, discord.py ...)
│   ├── bot/           # Discord bot (python -m globee.bot)
│   ├── main.py        # API server (uvicorn globee.main:app)
│   ├── install.py     # sets up the bot's globe and fairies
│   └── demo.py        # terminal demo
├── infra/             # Keycloak and Phoenix setup
├── tests/             # core/, adapters/, agents/{name}/, bot/, integration/
├── docs/              # architecture, test plan, runbook ...
├── images/            # README screenshots
└── web/               # (planned) 3D globe, approval inbox, dashboard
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
* Record each person's code, PRs, tests and reviews in `contributions.md`.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- TEAM -->
<a id="team"></a>
## Team

| Name | Agents |
| --- | --- |
| Myungji Lee | Workout Agent |
| Justine Won | Fridge Keeper, Meetup Course Manager |
| Seungju Lee | Jeonse Fraud Detector, Project Reviver, Mentality Forge |

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- LICENSE -->
<a id="license"></a>
## License

The team will choose a license and add it as a `LICENSE` file.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- ACKNOWLEDGMENTS -->
<a id="acknowledgments"></a>
## Acknowledgments

* [HOUSE-SAFE-PRJ](https://github.com/Jyundev/HOUSE-SAFE-PRJ): referenced for jeonse fraud checks and data sources. No code was copied.
* [Public Data Portal](https://www.data.go.kr): Korean Ministry of Land, Infrastructure and Transport transaction data
* [Open-Meteo](https://open-meteo.com) (CC BY 4.0): weather data for the Workout Agent (planned)
* [React Three Fiber](https://github.com/pmndrs/react-three-fiber), [drei](https://github.com/pmndrs/drei)
* [Best-README-Template](https://github.com/othneildrew/Best-README-Template)
* [Shields.io](https://shields.io)

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- MARKDOWN LINKS & IMAGES -->
[contributors-shield]: https://img.shields.io/github/contributors/mjlee0914/my-home.svg?style=for-the-badge
[contributors-url]: https://github.com/mjlee0914/my-home/graphs/contributors
[issues-shield]: https://img.shields.io/github/issues/mjlee0914/my-home.svg?style=for-the-badge
[issues-url]: https://github.com/mjlee0914/my-home/issues
[license-shield]: https://img.shields.io/github/license/mjlee0914/my-home.svg?style=for-the-badge
[license-url]: https://github.com/mjlee0914/my-home/blob/main/LICENSE
[product-screenshot]: images/main.png
[Python-badge]: https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white
[Python-url]: https://www.python.org/
[LangGraph-badge]: https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge&logo=langchain&logoColor=white
[LangGraph-url]: https://langchain-ai.github.io/langgraph/
[Postgres-badge]: https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white
[Postgres-url]: https://www.postgresql.org/
[FastAPI-badge]: https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white
[FastAPI-url]: https://fastapi.tiangolo.com/
[React-badge]: https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB
[React-url]: https://react.dev/
[Three-badge]: https://img.shields.io/badge/Three.js-000000?style=for-the-badge&logo=threedotjs&logoColor=white
[Three-url]: https://threejs.org/
