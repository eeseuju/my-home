<a id="readme-top"></a>

<p align="right"><a href="README.md">한국어</a> | <strong>English</strong></p>

[![Contributors][contributors-shield]][contributors-url]
[![Issues][issues-shield]][issues-url]
[![License][license-shield]][license-url]

<br />
<div align="center">
  <a href="https://github.com/mjlee0914/my-home">
    <img src="images/logo.png" alt="Agent House logo" width="96" height="96">
  </a>

  <h1 align="center">🏠 Agent House (우리 집)</h1>

  <p align="center">
    A personal Life OS where every object in your home is an agent with its own job.
    <br />
    The dog sniffs out jeonse fraud, the penguin fridge picks out spoiled food, and the hamster keeps your workouts from fizzling out after three days.
    <br />
    <br />
    <a href="docs/architecture.md"><strong>Architecture docs (Korean) »</strong></a>
    <br />
    <br />
    <a href="#usage">Run the Demo</a>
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
        <li><a href="#workflow">Workflow</a></li>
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
    <li><a href="#testing">Test Scenarios</a></li>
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

[![Agent House main screen][product-screenshot]](images/main.png)

> 🚧 **Draft:** This screenshot is from an early prototype with sample data. The final design, 3D models, and features may change.

Everyday chores are scattered across many apps. Checking a single jeonse (lump-sum deposit rental) listing means jumping between a real-estate transaction site, the building register, a notes app, and a calendar, fridge expiry dates live only in your memory, and a new workout habit rarely survives three days.

**Agent House** hands each of these jobs to an object in your home. In a 3D room, click the dog, the penguin fridge, or the hamster and the agent inside wakes up to work. Before changing anything in an external system, it always asks a human first via KakaoTalk.

* **Agents we will actually use:** Each of the three team members builds one agent for their own daily life.
* **The house owns shared features:** Approval, KakaoTalk notifications, audit logs, and rollback on failure are provided by the platform. An agent plugs in as long as it follows the contract.
* **Knows when to stop:** It pauses before external changes, rolls back what it already changed if something fails midway, and hands off to a human when it cannot roll back.

<a id="agents"></a>
### Agents

| Object | Agent | What it does | Owner |
| --- | --- | --- | --- |
| 🐕 Dog | **Jeonse Fraud Detector Dog** | Takes a region or a listing post, checks the jeonse-to-price ratio and building use with MOLIT real transaction prices and the building register, and, once approved, creates a viewing appointment and a pre-contract to-do list | Seungju Lee |
| 🐧 Penguin fridge | **Fridge Guardian Penguin** | Looks at expiry dates and food recall info and tells you "Toss it / Eat it today / It's fine" | Justine Won |
| 🐹 Hamster (wheel on the desk) | **Three-Day Hamster** | Watches the workouts you register (Pilates, running, hiking, gym, PT, boxing…). If nothing is logged for 3 days or you fall behind your weekly goal, it proposes a workout in a free slot; on approval it creates a calendar event and a gear to-do. Stays quiet while you are on track | Myungji Lee |

> The representative use case for evaluation is the **Jeonse Fraud Detector Dog**. This flow demonstrates the three external tools, human approval, compensation, and tests T1–T8.

<a id="current-status"></a>
### Current Status

| Item | Status |
| --- | --- |
| 3D house prototype (room, clickable dog/penguin fridge/hamster, sample panels) | ✅ Done (sample data) |
| Real-time team memo board (prototype wall) | ✅ Done |
| Architecture & agent contract design | ✅ Draft ([docs/architecture.md](docs/architecture.md)) |
| Shared platform (approval, KakaoTalk outbox, audit log, compensation, scheduler) | 🚧 Planned |
| Jeonse Fraud Detector Dog graph and external integrations | 🚧 Planned |
| Fridge Guardian Penguin, Three-Day Hamster | 🚧 Planned |
| T1–T8 scenario tests | ⏳ Upcoming |

<a id="built-with"></a>
### Built With

* [![Python][Python-badge]][Python-url]
* [![LangGraph][LangGraph-badge]][LangGraph-url]
* [![FastAPI][FastAPI-badge]][FastAPI-url]
* [![React][React-badge]][React-url]
* [![Three.js][Three-badge]][Three-url]
* [React Three Fiber](https://r3f.docs.pmnd.rs/) + [drei](https://drei.docs.pmnd.rs/)

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- HOW IT WORKS -->
<a id="how-it-works"></a>
## How It Works

<a id="architecture"></a>
### Architecture

```text
web/ (3D house) ──▶ platform/api ──▶ runner (runs & resumes LangGraph)
                                         │
                        ┌────────────────┼────────────────┐
                    agents/dog      agents/fridge     agents/workout
                        │  access only via ctx (approval, KakaoTalk, audit, compensation)
                        ▼
                    adapters/ (public data, Google Calendar, to-do app, KakaoTalk)
```

* **The house (`platform/`)**: Provides approval tokens, KakaoTalk delivery with quiet hours, audit logs, do/undo compensation, and the scheduler. It knows no agent by name.
* **The furniture (`agents/{name}/`)**: Each owner edits only their own folder. Agents never import each other.
* **External writes go only through an `Action` (do / undo / verify).** That way approval, auditing, and compensation are attached automatically.

See [docs/architecture.md](docs/architecture.md) (Korean) for the full contract and rules.

<a id="workflow"></a>
### Workflow (Jeonse Fraud Detector Dog)

```text
1. Detect      5-minute patrol (scheduled) or region/listing input from the house
2. Assess      LLM extracts address, deposit, area → query public data → rules decide the risk level
3. Approve     pause with interrupt → KakaoTalk card → approve/reject on a confirmation page
4. Execute     Google Calendar viewing appointment → to-do app pre-contract tasks
               (on failure, delete what was already created in reverse order)
5. Verify &    re-query to confirm the changes → KakaoTalk completion notice
   notify
```

Risk is decided by **rule code**. The LLM only extracts information and writes sentences.

| Check | Data | 🔴 Danger | 🟡 Caution |
| --- | --- | --- | --- |
| Jeonse-to-price ratio | MOLIT real transaction prices | 80% or higher | 70–80% |
| Building use | MOLIT building register | Not residential (e.g., neighborhood living facility) | Officetel |

> Results are for reference only, based on public data, and are not legal advice. A human reviews the contract and checks the property registry.

<a id="workflow-workout"></a>
### Workflow (Three-Day Hamster)

```text
1. Detect     Daily schedule at 08:30 (right after quiet hours end)
2. Collect    Registered activities + last 7 days of logs + calendar (booked PT, Pilates) + completed to-dos
3. Extract    LLM maps calendar titles/notes to a registered activity and duration → schema validation
4. Decide     Rules: no workout for 3 days, or behind the weekly goal → pick a free slot and activity
              (if on track, no run is created; only SKIPPED is logged)
5. Approve    Pause with interrupt → KakaoTalk card "Add a 30-min run tomorrow at 19:00?" → approve/reject
6. Execute    Google Calendar workout event → to-do app "Pack running shoes"
              (if the to-do fails, delete the event → re-check)
7. Verify     Re-read to confirm → KakaoTalk done message
```

The LLM only extracts `{source_id, activity: registered | null, minutes: 1-600, date: not in future}`. Alerts and slot choice are **rule code**; it never recommends intensity or weights.

<a id="external-tools"></a>
### External Tools

| Type | Tool | Role | Write | Compensation |
| --- | --- | --- | --- | --- |
| Required 1 | Public Data Portal (MOLIT real transaction prices & building register) | Evidence for risk checks | Read | - |
| Required 2 | Google Calendar | Viewing appointments | ✅ | Delete event |
| Required 3 | To-do app (Todoist by default, swappable) | Pre-contract tasks / workout gear; completed tasks read as workout logs | ✅ | Delete task |
| Supporting | KakaoTalk Message API | Approval requests, completion notices | ✅ | Irreversible → correction message |
| Supporting | MOIS Road Name Address API | Address → legal-dong code | Read | - |

> **The to-do app is swappable.** Agents only use `TodoPort` in `adapters/todo/` (create, delete, get, find by business key, list completed). Todoist is the default; switching to a to-do service built by the team means adding one adapter that implements the same interface (`TODO_PROVIDER`).
> * A service the team builds itself may **not count toward the three external tools** (it is treated like an internal DB). Confirm with the tutor first.
> * Building our own app inspired by a real service is fine, but calling another service's private API is off-limits (terms of service, account bans). Only official public APIs are connected.

<a id="safety"></a>
### Safety

* **No changes before approval:** External writes always happen only after approval. Simply opening the link does not approve anything; a one-time, 24-hour signed token is verified via POST.
* **Duplicate protection:** A business key blocks runs already in progress, and before writing, it checks whether the same event or task already exists.
* **A timeout is not a failure:** If a write's result is unclear, it checks by querying. If it still can't tell, it hands off as `MANUAL_REQUIRED`.
* **Compensation:** If something fails after partial success, completed work is undone in reverse order and re-queried. If compensation also fails, the remaining state and recovery steps are recorded in the runbook.
* **KakaoTalk quiet hours:** Checks finished between 23:00 and 08:00 are batched and sent at 08:00.
* **Audit log:** Each run appends state transitions, external calls, approver, errors, and compensations to a JSONL file (append-only). Addresses are stored only down to the dong (neighborhood) level.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- GETTING STARTED -->
<a id="getting-started"></a>
## Getting Started

<a id="prerequisites"></a>
### Prerequisites

* Python 3.12+
* Node.js 20+
* Keys to obtain
  * [Public Data Portal](https://www.data.go.kr) serviceKey: apartment / row-house & multi-family sale and rent transaction prices, Building HUB building register
  * [Road Name Address API](https://business.juso.go.kr) approval key
  * Google Calendar service account (share a test calendar with the service account)
  * To-do app API token (Todoist by default, or the team's own to-do service key)
  * [Kakao Developers](https://developers.kakao.com) app (Kakao Login, `talk_message` consent)
  * An API key for the LLM you plan to use

> All external changes are made only on test accounts and a test calendar.

<a id="installation"></a>
### Installation

1. Clone the repo.
   ```sh
   git clone https://github.com/mjlee0914/my-home.git
   cd my-home
   ```
2. Install backend dependencies.
   ```sh
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Fill in the environment variables. Never commit `.env`.
   ```sh
   cp .env.example .env
   ```
   ```env
   DATA_GO_KR_SERVICE_KEY=your-decoded-key
   JUSO_CONFM_KEY=your-juso-key
   GOOGLE_SERVICE_ACCOUNT_FILE=./secrets/sa.json
   GOOGLE_CALENDAR_ID=xxxx@group.calendar.google.com
   TODO_PROVIDER=todoist            # todoist | house_todo
   TODO_API_TOKEN=your-token
   TODO_API_BASE=                    # only for the team's own to-do service
   KAKAO_REST_API_KEY=your-rest-api-key
   KAKAO_REFRESH_TOKEN=your-refresh-token
   APPROVAL_BASE_URL=https://your-fixed-domain.ngrok-free.app
   APPROVAL_LINK_SECRET=change-me
   LLM_API_KEY=your-llm-key
   ```
4. Install frontend dependencies.
   ```sh
   cd web
   npm install
   ```

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- USAGE -->
<a id="usage"></a>
## Usage

1. Start the backend and scheduler.
   ```sh
   uvicorn platform.api:app --reload
   ```
2. Start the 3D house.
   ```sh
   cd web && npm run dev
   ```
3. Open the house in your browser and click an object.

   | Main | Detector Dog | Penguin Fridge | Three-Day Hamster |
   | --- | --- | --- | --- |
   | ![Main](images/main.png) | ![Detector Dog](images/dog.png) | ![Fridge](images/fridge.png) | ![Three-Day Hamster](images/workout.png) |

4. Enter a region in the Detector Dog to see risky complexes. Choose "Go see it" and an approval request arrives on KakaoTalk. Tap the KakaoTalk button → approve on the confirmation page, and the changes are applied to Calendar and the to-do app.
5. Register your workouts with the hamster; every morning it checks for a 3-day gap or a missed weekly goal and proposes a workout the same way.

> To open the approval page on your phone, expose only the approval page on a fixed domain (ngrok, etc.) and register that domain in Kakao Developers.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- TESTING -->
<a id="testing"></a>
## Test Scenarios

```sh
pytest tests/platform tests/agents
pytest tests/scenarios   # T1–T8
```

| ID | Test | Expected result |
| --- | --- | --- |
| T1 | Normal → approve | SUCCEEDED, event & task created, then re-queried |
| T2 | Normal → reject | REJECTED, no external changes |
| T3 | Invalid input / broken LLM output | FAILED after 2 retries, no writes |
| T4 | Same event received again | No new run, no duplicates |
| T5 | Same approval resent / unauthorized approval | Both rejected |
| T6 | External API error / timeout | Limited retries; writes decided after querying |
| T7 | Task creation fails after event creation | Event deleted and re-queried, COMPENSATED |
| T8 | Event deletion also fails | MANUAL_REQUIRED, recorded in runbook |

Results, and whether each used real calls or fault injection, are recorded in `tests/scenarios/RESULTS.md`.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- ROADMAP -->
<a id="roadmap"></a>
## Roadmap

- [x] Topic & concept finalized (house + personal agents)
- [x] 3D house prototype
- [x] Architecture & agent contract draft
- [ ] Shared platform
    - [ ] Agent contract, FakeAgent
    - [ ] Approval (KakaoTalk card → confirmation page → resume)
    - [ ] Audit log, outbox, compensation executor, scheduler
- [ ] Jeonse Fraud Detector Dog + T1–T8
- [ ] Fridge Guardian
- [ ] Three-Day Hamster (register workouts, 3-day alert, slot proposals)
- [ ] Pick the to-do adapter (Todoist / team-built service)
- [ ] Replace 3D models (GLB)
- [ ] Optional: recover after restart with a persistent Checkpointer

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- PROJECT STRUCTURE -->
<a id="project-structure"></a>
## Project Structure

```text
├── platform/      # The house: contract, runner, approval, outbox, audit, compensation, scheduler, API
├── agents/        # The furniture: dog/, fridge/, workout/
├── adapters/      # External tools: public data, Calendar, todo/ (Todoist or own service), KakaoTalk
├── web/           # 3D house (Model.jsx + Panel.jsx per object)
├── tests/         # platform/, agents/, scenarios/
├── docs/          # problem.md, architecture.md, runbook.md
├── logs/          # Audit logs (not committed)
└── images/        # README screenshots
```

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- CONTRIBUTING -->
<a id="contributing"></a>
## Contributing

1. Create an issue or pick one assigned to you.
2. Create a branch (`git checkout -b feat/dog-risk-rules`).
3. Commit (`git commit -m "feat(dog): add jeonse ratio rule"`).
4. Push (`git push origin feat/dog-risk-rules`).
5. Open a PR and get a review from **at least one other team member**.

* Edit agent code only inside your own `agents/{name}/` folder.
* PRs that change `platform/` must pass the FakeAgent tests.
* Never commit keys, tokens, `.env`, or real personal data.
* Record each person's code, PRs, tests, and reviews in `contributions.md`.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- TEAM -->
<a id="team"></a>
## Team

| Name | Agent | Platform role |
| --- | --- | --- |
| Myungji Lee | Three-Day Hamster | (TBD) |
| Justine Won | Fridge Guardian Penguin | (TBD) |
| Seungju Lee | Jeonse Fraud Detector Dog | (TBD) |

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- LICENSE -->
<a id="license"></a>
## License

A license will be added as a `LICENSE` file once the team decides on one.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- ACKNOWLEDGMENTS -->
<a id="acknowledgments"></a>
## Acknowledgments

* [HOUSE-SAFE-PRJ](https://github.com/Jyundev/HOUSE-SAFE-PRJ): Referenced for the jeonse fraud check items and data sources. No code was taken.
* [Public Data Portal](https://www.data.go.kr): MOLIT real transaction prices & building register, MFDS food nutrition data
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
[FastAPI-badge]: https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white
[FastAPI-url]: https://fastapi.tiangolo.com/
[React-badge]: https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB
[React-url]: https://react.dev/
[Three-badge]: https://img.shields.io/badge/Three.js-000000?style=for-the-badge&logo=threedotjs&logoColor=white
[Three-url]: https://threejs.org/
