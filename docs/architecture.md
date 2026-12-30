# 글로비 (Globee) — 통합 계획

> 작성일: 2026-12-23 · 기준: 팀 노션 "글로비 통합 계획"
> 한 줄 요약: **플랫폼이 승인·감사·알림·보상을 공통으로 제공하고, 에이전트는 정해진 계약만 지키면 어느 스노우글로브에나 붙는다.**

> [!NOTE]
> 이 문서는 **목표 구조**입니다. 아직 코드에 없는 부분은 [0. 지금 코드와 다른 점](#0-지금-코드와-다른-점)에 모았습니다.

---

## 0. 지금 코드와 다른 점

`dev` 기준(`4be583f`)으로 코드에 있는 것과 이 문서의 목표를 비교했습니다.

| 항목 | 지금 코드 | 이 문서의 목표 |
| --- | --- | --- |
| core 모듈 | `contract`, `states`, `errors`, `runner`, `store`, `db`, `log`, `api`, `scheduler`, `outbox`, `retry`, `auth` | `registry`, `approvals`, `compensation`, `audit` 추가 |
| `PlatformContext` | `workspace_id`, `installation_id`, `config`, `request_approval`, `execute`, `send` | `audit`, `notify` 추가 |
| 멈춘 실행 정리 | API 서버의 스케줄러가 5분마다 `Runner.close_stale()`을 부름 | 같음 |
| 승인 만료 | 24시간이 지난 승인 대기를 스케줄러가 5분마다 `EXPIRED`로 바꿈 | 같음 |
| 캘린더 어댑터 | `adapters/google_calendar.py` 한 파일 | `adapters/calendar/`(`port.py`, `google.py`) |
| 등록된 에이전트 | `dog`, `calendar`, `organizer`, `fridge`, `forge`, `workout`, `translator` | `dog`, `workout`, `fridge`, `reviver`, `forge` |
| 방해 금지 | `AgentConfig`를 물려받은 설정(`dog`, `forge`)은 `quiet_hours`, 세 요정은 기본 23:00~08:00. 알림(봇 토큰과 채널이 있으면 봇, 없으면 웹훅)은 API 서버가 1분마다 보냄. 봇 토큰이 있으면 봇 글로브에 설치된 모든 에이전트의 승인 요청과, 봇 카드가 있는 실행의 결과는 웹훅으로 보내지 않음. 봇이 3분 넘게 조용하면 웹훅으로도 보냄. 봇이 스스로 올리는 글도 `quiet_hours`를 지키고(명령·버튼 뒤에는 바로), 결과는 올렸던 카드를 고쳐 알림 | 에이전트별 `quiet_hours` (운동은 23:00~06:30) |
| 날씨 | 없음 | `adapters/open_meteo.py`, `core/weather.py`, `GET /workspaces/{ws}/weather` |

---

## 1. 개념

| 화면의 말 | 코드 이름 | 뜻 |
| --- | --- | --- |
| 스노우글로브 | `Workspace` | 집, 회사 같은 공간 |
| 에이전트 종류 | `Agent` (계약을 구현한 코드) | 탐지견의 코드. 한 번만 만든다 |
| 글로브 안의 요정 | `AgentInstallation` | 특정 글로브에 설치된 탐지견과 그 설정 |

| phase | agent | code name | owner | trigger | integrations |
| --- | --- | --- | --- | --- | --- |
| 1 | 전세사기탐지 | `dog` | 이승주 | 매물 접수 즉시(남은 것은 5분 스케줄) | 공공데이터(읽기), Calendar, Discord |
| 1 | 운동에이전트 | `workout` | 이명지 | 매일 06:30 | Open-Meteo(읽기), Calendar, 메신저 |
| 1 | 냉장고지킴이 | `fridge` | 원정린 | 18:00쯤 레시피 제안, 유통기한 임박 | |
| 2 | 모임코스매니저 | | 원정린 | | |
| 2 | 프로젝트소생기 | `reviver` | 이승주 | 매일 09:00 또는 직접 실행 | GitHub(활동 읽기, 기록 쓰기), Linear, Discord (초안) |
| 2 | 멘탈리티제련소 | `forge` | 이승주 | 웹에서 글 제출 | Calendar(빈 시간 읽기), Todoist, Discord 고지서 |
| 2 | 번역 요정 | `translator` | 원정린 | 노트북의 별도 프로그램이 5분마다 새 메일 확인 | Gmail·Google Drive·Dropbox·네이버 대용량 첨부(읽기) |

제련소(`forge`)는 설정값 `FORGE_ENCRYPTION_KEY`, `FORGE_HMAC_KEY`로 글을 잠가 저장한다. 원문은 24시간 안에, 정리 결과는 `report_days`(기본 7일) 뒤에 지우고, 일기로 보관한 것은 직접 지울 때까지 남긴다. 제련소를 꺼도 기한이 지난 것은 지운다. 지우면 끝난 실행의 checkpoint도 지운다. Todoist 할 일, Discord 고지서, 실행 기록, 감사로그는 남는다. 실제 서비스로는 아직 확인하지 않았다.

번역 요정(`translator`)은 메일로 온 영상과 음성을 받아써서 한국어 ↔ 영어 자막으로 만든다. 밖에 쓰지 않아서 `Action`과 승인 카드가 없고, 질문 카드로만 답을 받는다. 받기, 받아쓰기, 번역은 오래 걸려서 스케줄러 대신 `python -m globee.agents.translator`가 맡는다. 공용 DB(`translator_jobs`)에는 메일 ID, 진행 상태, 파일의 종류와 개수만 두고 고객 정보와 원문은 노트북에만 둔다. 켜는 방법은 [runbook](runbook.md#번역-요정)에 있다.

### 에이전트 통합 전체 흐름

```mermaid
flowchart LR
  U["사용자"] --> WEB["web/<br/>3D 글로브, 승인함, 종합 대시보드"]
  WEB --> KC["Keycloak"]
  WEB --> API["core/api.py"]
  subgraph Platform["core/"]
    API --> RUN["runner 실행·재개"]
    SCH["scheduler"] --> RUN
    APR["approvals 승인"]
    CMP["compensation 되돌리기"]
    OUT["outbox 알림"]
    AUD["audit 감사로그"]
  end
  subgraph Agents["agents/"]
    A1["dog"]
    A2["workout"]
    A3["fridge"]
    A4["reviver"]
    A5["forge"]
    A6["translator"]
  end
  RUN --> Agents
  Agents -->|ctx로만 접근| APR & CMP & OUT & AUD
  CMP --> ADP["adapters/ 외부 도구"]
  OUT --> ADP
  Platform --> DB[("Neon")]
```

### 모든 에이전트 공통 흐름

```mermaid
flowchart LR
  T["시작: 사용자 입력, 스케줄"] --> D{"이미 처리한 업무 키인가?"}
  D -- "예" --> X["기존 실행 반환"]
  D -- "아니요" --> C["정보 모으기"]
  C --> L["LLM: 구조화"]
  L -- "검증 실패, 재시도 소진" --> FA["FAILED"]
  L --> R{"규칙: 할 일이 있나?"}
  R -- "없음" --> S["SKIPPED"]
  R -- "있음" --> W["WAITING_APPROVAL"]
  W --> H{"사람의 결정"}
  H -- "거절" --> E1["REJECTED"]
  H -- "24시간 무응답" --> E2["EXPIRED"]
  H -- "승인" --> A["EXECUTING: Action을 순서대로 실행"]
  A -- "모두 성공, 재조회 확인" --> OK["SUCCEEDED"]
  A -- "중간 실패" --> B["COMPENSATING: 역순으로 되돌리기"]
  B -- "되돌림 확인" --> F["COMPENSATED"]
  B -- "되돌리기 실패" --> M["MANUAL_REQUIRED"]
  A -- "결과를 알 수 없음" --> M
```

---

## 2. 폴더 구조

```text
my-home/
├── src/globee/
│   ├── core/                # 공통. 에이전트 이름을 모른다
│   │   ├── contract.py      # Agent, Action, ApprovalCard, PlatformContext
│   │   ├── states.py        # RunStatus와 허용된 상태 전이
│   │   ├── errors.py        # 공통 오류
│   │   ├── db.py, models.py # Neon 연결, 공통 테이블, Checkpointer
│   │   ├── store.py         # 실행·승인·감사로그 저장
│   │   ├── runner.py        # 실행, 승인 후 재개, 되돌리기
│   │   ├── retry.py         # 조회 다시 시도
│   │   ├── toolcalls.py     # 판단할 때 한 조회 기록
│   │   ├── auth.py          # API 토큰·Keycloak 검사
│   │   ├── outbox.py        # 알림 발송, 방해 금지, 재시도
│   │   ├── scheduler.py     # 정기 실행과 정리
│   │   ├── log.py           # 로그 설정
│   │   └── api.py           # 웹용 API
│   ├── agents/              # 각자 자기 폴더만 수정
│   │   ├── __init__.py      # AGENTS 등록 목록
│   │   ├── dog/             # 전세사기탐지
│   │   ├── calendar/        # 캘린더 요정
│   │   ├── organizer/       # 정리 요정
│   │   ├── fridge/          # 냉장고지킴이
│   │   ├── forge/           # 멘탈리티제련소
│   │   ├── translator/      # 번역 요정. worker.py는 따로 켠다
│   │   └── workout/         # 운동
│   ├── adapters/            # 외부 도구 연결 (공유): google_calendar, google_sheets,
│   │                        # todoist, discord, llm, public_data, tracing,
│   │                        # gmail, shared_files, speech, media
│   ├── bot/                 # Discord 봇: app.py(화면), desk.py(창구)
│   ├── main.py              # API 서버
│   ├── install.py           # 봇 글로브와 요정 설치
│   └── demo.py              # 터미널 데모
├── infra/                   # Keycloak·Phoenix 실행 설정
├── tests/                   # core/, adapters/, agents/{name}/, bot/, integration/
├── docs/                    # 설계, 시험 계획, runbook 등
└── images/                  # README 스크린샷
```

### 규칙

1. 에이전트끼리 import하지 않는다.
2. 플랫폼은 에이전트 이름을 모른다. 등록된 목록만 돈다.
3. 외부 쓰기는 `Action`(do/undo/verify)으로만 한다. 그래야 승인·감사·보상이 붙는다.
4. 외부 변경 전에는 반드시 승인받는다. 어떤 설정으로도 끌 수 없다.
5. 중요한 분기는 규칙 코드가 정한다. LLM은 추출과 문장 정리만 맡는다.
6. `rules.py`는 LangGraph·DB·외부 API를 모른다.
   - 흐름은 `graph.py`, 연결은 `adapters/`가 맡는다.
7. 코드에 `if 글로브 == "회사"`를 쓰지 않는다.
   - 설정값 → 규칙 교체 → 새 에이전트 순서로 해결한다.

---

## 3. 에이전트 계약 (`core/contract.py`)

```python
@dataclass
class Action:
    """외부 쓰기 하나. 승인 후에만 실행되고, 실패하면 역순으로 되돌린다."""

    name: str  # "calendar.create_event"
    do: Callable[[dict, str], str]  # (입력, 표식) -> external_id. 표식을 함께 남긴다
    undo: Callable[[str], None]  # 되돌리기
    verify: Callable[[str], bool]  # 지금 외부에 있는지 재조회
    find_existing: Callable[
        [str], str | None
    ]  # 표식 -> 이미 만든 external_id. 확인할 수 없으면 LookupUnavailable


@dataclass
class Step:
    """실행할 Action 한 번. 할 일 3개를 만들면 Step도 3개다."""

    action: str  # "todo.create_task"
    input: dict
    item: str = ""  # 같은 Action을 여러 번 할 때 구분값 (순번, 이슈 ID)


@dataclass
class ApprovalCard:
    title: str
    summary: list[str]  # 판단 근거 2~3줄
    planned: list[str]  # 승인하면 만들어질 것
    approve_label: str = "진행"
    reject_label: str = "멈춤"
    choices: list[str] = field(default_factory=list)  # 비어 있으면 승인·거절만


class Agent(Protocol):
    name: str  # "dog"
    title: str  # "전세사기탐지"
    schedule: str | None  # cron 또는 None
    run_on_accept: (
        bool  # 접수하면 바로 실행할지. 탐지견·제련소는 True
    )
    config_model: type[BaseModel]  # 글로브마다 다르게 줄 설정과 허용 범위

    def accept(
        self, ctx, payload: dict
    ) -> str: ...  # 사용자 입력을 검증해 내 테이블에 저장, 접수 ID 반환
    def collect(self, ctx) -> list[dict]: ...  # 새로 처리할 대상
    def business_key(self, item: dict) -> str: ...  # 중복 확인용 업무 키
    def build_graph(self, ctx): ...  # StateGraph
    def approval_card(self, state: dict) -> ApprovalCard: ...
    def actions(self, ctx) -> dict[str, Action]: ...  # 허용된 쓰기 목록
```

- `verify`는 "지금 있는가"만 답한다. 만든 뒤에는 `True`, 되돌린 뒤에는 `False`여야 정상이다.
- 표식은 `run_id` 또는 `run_id:item`이다. `do`는 만들 때 이 표식을 외부에 함께 남긴다. `find_existing`은 읽기만 한다. "없음"은 `None`, "확인할 수 없음"은 예외 `LookupUnavailable`로 구분하며 예외면 `MANUAL_REQUIRED`가 된다.
- `choices`가 있으면 승인할 때 그중 하나를 함께 보내고 서버가 허용된 값인지 다시 검사한다. 소생기의 부활·연명·정리, 운동의 "가볍게"가 여기에 해당한다.
- 사용자 입력이 없는 에이전트의 `accept`는 "지원하지 않음"으로 거절한다. `run_on_accept`가 참이면 플랫폼이 접수 직후 `collect`를 한 번 불러 실행을 만들고, 거짓이면 다음 스케줄까지 기다린다.
- 대시보드용 카드 변환은 선택 기능으로 추가한다. 지금 계약에는 넣지 않는다.

---

## 4. 플랫폼 컨텍스트

```python
@dataclass
class PlatformContext:
    workspace_id: str
    installation_id: str
    config: BaseModel  # config_model로 검증을 마친 값
    audit: Audit
    request_approval: Callable  # 멈추고 승인 요청
    execute: Callable  # Step 목록을 순서대로 실행, 실패 시 역순 되돌리기
    notify: Callable  # outbox를 거쳐 알림
```

> [!WARNING]
> LangGraph는 승인 후 재개할 때 멈췄던 노드를 처음부터 다시 실행한다. 승인 노드 안에서 멈추기 전에 외부 쓰기나 알림을 직접 하지 않는다. 승인 요청 알림은 `outbox`에 실행당 한 번만 등록되게 한다.

---

## 5. 상태와 저장소

### 상태 전이

아래 표에 없는 상태(`SUCCEEDED`, `SKIPPED`, `REJECTED`, `EXPIRED`, `FAILED`, `COMPENSATED`, `MANUAL_REQUIRED`)는 끝난 상태다.

| 지금 | 다음으로 갈 수 있는 상태 |
| --- | --- |
| `RECEIVED` | `VALIDATED`, `FAILED` |
| `VALIDATED` | `PLANNED`, `SKIPPED`, `FAILED` |
| `PLANNED` | `WAITING_APPROVAL`, `SKIPPED`, `FAILED` |
| `WAITING_APPROVAL` | `EXECUTING`, `REJECTED`, `EXPIRED` |
| `EXECUTING` | `SUCCEEDED`, `FAILED`(아무것도 만들지 못한 것이 확실할 때), `COMPENSATING`, `MANUAL_REQUIRED` |
| `COMPENSATING` | `COMPENSATED`, `MANUAL_REQUIRED` |

### 공통 테이블

```mermaid
erDiagram
  workspaces ||--o{ agent_installations : "설치"
  agent_installations ||--o{ runs : "실행"
  runs ||--o| approvals : "승인"
  runs ||--o{ outbox : "알림"
  runs ||--o{ audit : "감사로그"
  workspaces {
    uuid id PK
    text owner_user_id "Keycloak 사용자 ID, 글로브 주인"
    text name
  }
  agent_installations {
    uuid id PK
    uuid workspace_id FK
    text agent "dog"
    jsonb config "키 값은 넣지 않음"
    boolean enabled
  }
  runs {
    uuid id PK
    uuid installation_id FK
    text business_key
    int attempt "다시 실행할 때 1씩 증가"
    text status
    jsonb external_ids
    jsonb errors
    timestamptz created_at
    timestamptz updated_at
  }
  approvals {
    uuid run_id PK
    text decision "approved, rejected, expired"
    text choice "선택지가 있을 때만"
    text decided_by
    text reason
    timestamptz expires_at
    timestamptz decided_at
  }
  outbox {
    uuid id PK
    uuid run_id FK
    text kind "approval_request, result"
    jsonb payload
    text status "pending, sent, failed"
    int tries
  }
  audit {
    bigint id PK
    uuid run_id FK
    timestamptz at
    text node
    text event
    text from_status
    text to_status
    text actor
    jsonb detail "마스킹한 내용"
  }
```

| 항목 | 규칙 |
| --- | --- |
| `thread_id` | `{agent}:{run_id}` |
| 중복 실행 | `(installation_id, business_key, attempt)`를 유일하게. 자동 실행은 항상 `attempt = 1`이라 같은 업무가 두 번 생기지 않는다. 사용자가 직접 "다시 실행"할 때만 늘린다 |
| 중복 승인 | `WAITING_APPROVAL`인 실행만 `EXECUTING`으로 바꾸는 갱신을 한 번에 처리하고, 바뀐 행이 없으면 거부 |
| 중복 알림 | `(run_id, kind)`를 유일하게 |
| 에이전트 테이블 | 이름은 `{agent}_*`, `installation_id`를 반드시 둔다 |
| 에이전트 상태 | `BaseState`(run_id, agent, status, approval, completed_actions, external_ids, errors, retry_count, compensation)를 상속 |
| 도구 키 | 실제 값은 `.env`. DB에는 연결 이름만 |
| Checkpointer | Postgres 방식(`PostgresSaver`). `Runner`에 주지 않으면 메모리 방식 |

### 에이전트 붙이기와 떼기

- **붙이기:** 폴더 추가 → `AGENTS`에 한 줄 → 글로브에 설치. 플랫폼 코드는 고치지 않는다.
- **떼기:** `enabled = false`. 새 실행은 멈추고, 승인 대기는 만료시키고, 실행 중인 건은 끝내거나 되돌린다. 기록은 남긴다.
- *[컨셉]* 글로비는 개인용 라이프스타일 매니저다. 모든 글로브는 한 사람만 쓰고 함께 쓰지 않는다.
  - **조직 글로브도 개인 공간이다.** 예) "칸트 라운지"는 칸트 부트캠프 생활을 관리하는 *나만의* 에이전트 방이다. 팀원과 함께 쓰는 공유 공간이 아니다.
  - 기본 글로브 "나의 방"은 일상, 조직 글로브는 그 조직과 관련된 일을 맡는 요정들이 산다.

### 캘린더 연결

- 서비스 계정은 하나를 함께 쓴다. **서비스 계정 이메일을 각 캘린더에 초대**하고, 캘린더 주인은 사용자로 둔다. 초대를 취소하면 접근도 끊긴다.
- 처음에는 글로브 하나에 캘린더 하나를 쓴다. 같은 글로브의 에이전트들은 제목 앞에 `[전세]`, `[운동]`처럼 표시한다.
- 설치 설정에는 연결 이름(`calendar_connection`)만 적고, 실제 캘린더 ID는 `.env`에 둔다.
- 서비스 계정은 초대받은 모든 캘린더에 접근할 수 있다. 그래서 플랫폼이 그 설치에 정해진 캘린더만 넘겨준다. 에이전트가 캘린더 ID를 직접 고르지 못하게 한다.
- 개발할 때는 각자 서비스 계정과 시험 캘린더를 따로 만들고 키 파일을 주고받지 않는다.
- 일반 사용자가 늘면 "구글로 로그인"(OAuth) 방식을 검토한다. 첫 버전에서는 제외한다.

---

## 6. 공통 정책 (플랫폼(core)이 보장)

**알림과 업무 메시지는 다르다.** `outbox` 알림은 되돌리지 않고 외부 도구로 세지 않는다. 운동의 루틴 카드처럼 승인 후 게시하는 업무 결과는 `Action`이며 보상 대상이다.

| 항목 | 정책 |
| --- | --- |
| 승인 | 웹에서 로그인한 글로브 주인, 또는 정해 둔 Discord 서버·채널에서 정해 둔 사용자 ID가 누른 버튼만 가능. 링크를 여는 것만으로 승인되지 않는다 |
| 승인 만료 | 24시간 → `EXPIRED`, 외부 변경 없음 |
| 알림 | Discord 채널 하나에 봇이 올림(봇이 없으면 웹훅). 기본 즉시. 요약과 링크만, 주소는 동 단위. 에이전트가 `notices`(상태 → 고정 문구)를 적으면 그 문구를 쓰고, 빈 글이면 그 상태는 알리지 않는다. `MANUAL_REQUIRED`는 끌 수 없다 |
| 방해 금지 | **에이전트별 설정** (`quiet_hours`). 기본 23:00~08:00, 그 사이 알림은 끝나는 시각에 모아서. 운동 에이전트는 기상 시간에 맞춰 23:00~06:30 |
| 알림 실패 | 롤백 없음. 최대 3회 재시도 후 감사로그 |
| 읽기 실패 | 2회 재시도 후 `FAILED` |
| timeout 값 | 읽기 10초, 쓰기 15초로 시작한다 (임시값) |
| 쓰기 timeout | 실패로 단정하지 않는다. `find_existing`으로 확인한다. 중복 방지 키나 직접 정한 ID가 있는 도구는 같은 내용으로 1회만 다시 보낼 수 있다. 그래도 알 수 없으면 `MANUAL_REQUIRED` |
| 최종 확인 | 모든 Step 뒤에 전부 `verify`한다. 하나라도 "없음"이거나 확인할 수 없으면 되돌리지 않고 `MANUAL_REQUIRED` |
| 보상 | 실패한 Step이 만들어지지 않은 것이 확실할 때만 되돌린다: `do`가 `RejectedError`를 냈거나 `do`를 부르기 전에 실패한 경우. 만든 순서의 역순으로 `undo` → `verify`. 하나가 실패해도 나머지는 계속 되돌린다. 모두 없어진 것을 확인하면 `COMPENSATED`, 아니면 `MANUAL_REQUIRED`. 결과를 모르면 아무것도 지우지 않고 `MANUAL_REQUIRED` |
| 멈춘 실행 | 마지막 변경이 10분보다 오래되면 `EXECUTING`·`COMPENSATING`은 `MANUAL_REQUIRED`, `RECEIVED`·`VALIDATED`·`PLANNED`는 `FAILED`. 이어서 실행하지 않는다 |
| LLM | `gpt-6-luna`, 실행 1건당 최대 3회(재시도 포함). 출력은 스키마로 검증. 모델 이름은 `.env` |
| 감사로그 | 추가만 하고 고치지 않는다. 비밀값, 주소 원문, 민감한 글은 남기지 않는다 |
| 입력 본문 | trigger로 받은 글은 에이전트 테이블에만 저장한다. 서버 로그, 감사로그, 오류 응답에 남기지 않는다 |
| Phoenix | LLM 입력·출력 본문은 보내지 않는다. 모델, 걸린 시간, 토큰 수, 결과 종류, 실행 번호, 승인·거절 표시만 보낸다. `PHOENIX_COLLECTOR_ENDPOINT`가 있을 때만 켜진다 |
| `collect` 실패 | 아직 실행이 없으므로 서버 로그에 오류 종류만 남기고 다음 회차에 다시 시도한다 |
| 시간 | 저장은 시간대 포함, 판단과 표시는 Asia/Seoul |
| 날씨 | Open-Meteo 하나를 운동 에이전트(예보)와 웹 연출(지금 날씨)이 함께 쓴다. 웹용은 글로브별 30분 캐시, 실패하면 마지막 값 또는 "맑음". 좌표는 동 단위(소수 2자리)로만 저장 |
| 입력 | 외부 글과 LLM 출력은 믿지 않는다. 허용된 도구와 대상만 실행한다 |

---

## 7. API

| 경로 | 설명 | 권한 |
| --- | --- | --- |
| `POST /workspaces` | 글로브 만들기 (`name`). 로그인한 사용자가 주인 | 로그인한 사용자 |
| `GET /workspaces/{ws}/agents` | 글로브에 설치된 에이전트와 친밀도. 점수(0~100)는 서버가 볼 때 계산한다. 승인 카드를 승인하면 오르고(거절·만료는 안 오름), 기본은 떨어지지 않는다(설정의 `affinity_` 칸으로 켤 수 있다). `together`는 간식을 뺀 친밀도 기록 수. 오르는 점수는 바꾼 뒤부터, 떨어지는 값은 지난 기록에도 적용 | 글로브 주인 |
| `PUT /workspaces/{ws}/agents/{name}` | 에이전트 설치. 이미 있으면 그대로 | 글로브 주인 |
| `PATCH /workspaces/{ws}/agents/{name}` | 보낸 설정만 바꾸기(`config`), 켜기·끄기(`enabled`) | 글로브 주인 |
| `POST /workspaces/{ws}/agents/{name}/trigger` | 사용자 입력 접수. 접수 ID를 돌려준다 | 글로브 주인 |
| `GET /workspaces/{ws}/agents/{name}/questions` | 에이전트가 지금 묻는 질문과 고를 것. 답은 `trigger`로 | 글로브 주인 |
| `GET /workspaces/{ws}/agents/{name}/view` | 에이전트가 열어 주는 읽기 전용 화면. 실행을 만들지 않는다 | 글로브 주인 |
| `GET /workspaces/{ws}/runs` | 실행 목록, 에이전트·상태로 거르기 | 글로브 주인 |
| `GET /workspaces/{ws}/counts` | `runs`·`approvals`·`outbox`·`audit` 줄 수. 이 글로브 것만 | 글로브 주인 |
| `GET /workspaces/{ws}/memos` | 메모판(`?scope=team`, `mine`). 내용은 로그·감사로그·추적에 남기지 않는다 | 글로브 주인 |
| `POST /workspaces/{ws}/memos` | 메모 붙이기. 200자, 종류마다 60개까지 | 글로브 주인 |
| `DELETE /workspaces/{ws}/memos/{memo_id}` | 메모 떼기 | 글로브 주인 |
| `GET /workspaces/{ws}/snacks` | 남은 간식(글로브마다). 친밀도 기록 하나에 1개, 안 사라짐 | 글로브 주인 |
| `POST /workspaces/{ws}/agents/{name}/snack` | 간식 하나를 주고 친밀도 올리기. 간식을 준 날은 쉰 날이 아니다. 점수는 서버가 정한다 | 글로브 주인 |
| `GET /workspaces/{ws}/overview` | 할 일(승인 대기, 질문, 다시 하지 않은 실패), 요정 상태, 간식, 최근 기록. 원문과 카드 내용은 없다. 요정 하나가 실패하면 `unavailable`에 적고 나머지는 준다 | 글로브 주인 |
| `GET /workspaces/{ws}/agents/{name}/overview` | 그 요정의 현황 글 | 글로브 주인 |
| `GET /workspaces/{ws}/records` | 에이전트들의 기록 카드를 최신순으로. `?agent=`로 거르기 | 글로브 주인 |
| `GET /runs/{run_id}` | 실행 상세와 감사로그 요약 | 글로브 주인 |
| `POST /runs/{run_id}/retry` | `FAILED`·`COMPENSATED`·`EXPIRED` 실행을 새 attempt로 다시 실행. 에이전트가 `collect`로 그 일을 다시 주지 않으면 409(`retry_saved_item`을 켠 `dog`, `forge`만 지난번 대상으로 실행) | 글로브 주인 |
| `GET /approvals/{run_id}` | 승인 카드 | 글로브 주인 |
| `POST /approvals/{run_id}/decision` | 승인·거절, 선택값(`choice`) | 글로브 주인 |
| `GET /workspaces/{ws}/weather` | 글로브 위치의 지금 날씨 (스노우볼·창문 연출용). Open-Meteo를 30분 캐시해서 돌려준다 | 글로브 주인 |

토큰이 없으면 401, 권한이 없으면 403, 이미 처리된 승인은 409, 입력이나 설정이 잘못됐으면 422를 돌려준다.

---

## 8. 프론트 (`web/`)

- 3D 글로브, 에이전트별 `Model.jsx`·`Panel.jsx`
- **실제 날씨 연출:** `GET /workspaces/{ws}/weather`로 지금 날씨를 받아 스노우볼 안(눈·비·꽃잎·낙엽)과 방 창문(낮/밤·비·눈·성에)을 바꾼다. 웹은 Open-Meteo를 직접 부르지 않는다(좌표를 화면 코드에 두지 않기 위해). 날씨 버튼으로 미리보기 전환 가능, 출처 "날씨: Open-Meteo" 표기. 자세한 규칙은 [`weather-effects.md`](../src/globee/agents/workout/weather-effects.md)
- 종합 대시보드: `web/` 안의 한 페이지로 추가한다
  - 각 에이전트가 자기 기록을 공통 카드(제목, 요약, 상태, 항목, 링크)로 바꿔 주고, 화면은 카드만 그린다
  - 카드를 누르면 레시피나 일기처럼 긴 글을 **문서 보기**로 읽는다. 원본은 각 에이전트 테이블에 있다
  - 글은 md 파일로 내보낼 수 있다. Notion으로 내보내기는 그다음에 붙인다. 글을 고치는 편집기는 만들지 않는다
  - 첫 버전은 읽기 전용으로 구현한다: 글로브 선택, 카드 목록, 상태로 거르기, 상세 창
- 다른 에이전트의 패널을 import하지 않는다. 패키지는 npm으로 관리한다

---

## 9. 테스트 전략

| 범위 | 내용 |
| --- | --- |
| 플랫폼 | `FakeAgent`로 승인·거절·만료·중복·timeout·보상 성공과 실패 |
| 에이전트 | 추출·판정 단위 테스트. LLM은 가짜 응답 |
| 시나리오 | 탐지견으로 T1~T8. 실제 호출과 오류 주입을 구분해 기록 |
| 확장 | E1 설정이 다른 두 글로브 / E2 플랫폼 수정 없이 에이전트 추가 / E3 승인 대기 중 비활성화 / E4 글로브 주인이 아닌 사용자는 403 |
| CI | 실제 Calendar·Todoist·Discord를 호출하지 않는다 |

---

## 10. 요구사항 → 채점 기준 → 할 일

T5는 중복 승인과 권한 없는 승인을 모두 기록한다. 실패한 시험은 지우지 않고 재시험과 나눠 남긴다.

| No. | 채점 항목 | 할 일 | 문서·증빙 |
| --- | --- | --- | --- |
| T1 | 업무 문제·자동화 범위 | 사용자, 기존·개선 흐름, 제외 범위 | `docs/problem.md` |
| T2 | 승인·성공·복구 정책 | 시험 전에 정책과 T1~T8 예상 결과 확정 | `docs/problem.md`, `tests/scenarios/plan.md` |
| T3 | 트리거·입력 검증 | 5분 스케줄, 회차 키, 실제 예약 실행 1회 이상 | `docs/architecture.md`, 실행 로그 |
| T4 | 상태·분기·LLM | 그래프, 상태 전이, 출력 스키마 | `docs/architecture.md` |
| T5 | 외부 도구 3종 | 권한, 입출력, timeout, 확인, 취소 방법 | `docs/tool-contracts.md` |
| T6 | HITL 중단·재개 | 승인 전 변경 없음, 같은 실행 재개 | T1·T2 기록 |
| T7 | 통합 시험 | 예상과 실제 비교, 실제/주입 구분 | `tests/scenarios/RESULTS.md` |
| T8 | 감사·비밀정보 | 실행별 이력, 마스킹 | 감사로그 내보내기, `docs/security.md` |
| T9 | 중복·timeout | 중복 키, 재조회 | T4·T5·T6 기록 |
| T10 | 보상·수동 복구 | 되돌린 뒤 재조회, 복구 순서 | T7·T8 기록, `docs/runbook.md` |
| T11 | 도입 판단 | 성공률 산식, 시간, 비용, 한계 | `report.md` |
| T12 | 협업·재현·시연 | 개인별 기여, 다른 팀원 재실행 | `README.md`, `contributions.md`, 발표자료, 태그 |

---

## 11. 나중에 검토할 아이디어

- 레시피 추천 RAG: 저장 → 조건 검색 → 통계 → RAG 순서로 넓힌다. 유통기한과 재고는 SQL로 정확히 찾고, "따뜻하고 간단한 것" 같은 느낌 검색에만 RAG를 쓴다.
- 일기 검색: 날짜와 태그로 찾는 것부터 한다. RAG는 글을 AI 회사에 다시 보내므로 본인이 켰을 때만 쓴다.
- Notion으로 내보내기: 노션에 종속된 환경을 너무 강요하는 데 익숙해지면 안 될 것 같다. 요즘 세상이 빠르게 돌아가는데 다양한 툴에 금방 익숙해지는 연습도 필요하지 않나.
