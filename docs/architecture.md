# 우리 집 (Agent House) — 아키텍처

> 작성일: 2026-12-22 · 상태: 초안 (팀 확정 전)
> 한 줄 요약: **집(플랫폼)이 승인·감사·알림·보상을 공통으로 제공하고, 에이전트(가구)는 정해진 계약만 지키면 꽂힌다.**

---

## 1. 개념

| 비유 | 실제 | 담당 |
| --- | --- | --- |
| 집 | 공통 플랫폼 (`platform/`) + 3D 랜딩 (`web/`) | 공동 |
| 강아지 (하트 쿠션) | 전세사기 탐지견 에이전트 (`agents/dog/`) | 승주님 |
| 펭귄 냉장고 | 냉장고 지킴이 펭귄: 유통기한·음식 관리 에이전트 (`agents/fridge/`) | 주스틴 |
| 햄스터 (책상 위 쳇바퀴) | 작심삼일 햄스터: 내가 등록한 운동의 3일 공백·주간 목표를 지키는 운동 코치 (`agents/workout/`) | 나 |

- 평가용 대표 Use Case: **전세사기 탐지견** (외부 도구 3종, HITL, 보상, T1~T8 전체 증빙) — 팀 확정 필요
- 펭귄 냉장고·햄스터는 같은 플랫폼 기능(승인, 카톡, 감사, 보상)을 재사용한다는 것을 시나리오 2~3개로 보여 준다

```mermaid
flowchart LR
  subgraph Web["web/ (3D 우리 집)"]
    M1[강아지 Model+Panel]
    M2[펭귄 냉장고 Model+Panel]
    M3[햄스터 Model+Panel]
  end
  subgraph Platform["platform/ (집)"]
    API[api.py /agents/...]
    RUN[runner.py 그래프 실행·재개]
    APR[approvals.py 승인 토큰·확인 페이지]
    OUT[outbox.py 카톡·방해 금지]
    AUD[audit.py 감사로그]
    CMP[compensation.py do/undo]
    SCH[scheduler.py 순찰]
  end
  subgraph Agents["agents/ (가구)"]
    A1[dog]
    A2[fridge]
    A3[workout]
  end
  ADP[adapters/ 외부 도구]
  Web --> API
  API --> RUN
  SCH --> RUN
  RUN --> A1 & A2 & A3
  A1 & A2 & A3 -->|ctx 로만 접근| APR & OUT & AUD & CMP
  CMP --> ADP
  OUT --> ADP
```

---

## 2. 폴더 구조

```text
house/
├── platform/              # 집: 공통 (에이전트 이름을 모름)
│   ├── contract.py        # 에이전트 계약 (Agent, Action, ApprovalCard)
│   ├── registry.py        # 에이전트 등록·조회
│   ├── runner.py          # LangGraph 실행, Checkpointer, 승인 후 재개
│   ├── approvals.py       # 승인 토큰 발급·검증, 확인 페이지
│   ├── outbox.py          # 카톡 발송, 방해 금지(23:00~08:00), 재시도
│   ├── audit.py           # 실행별 JSONL 감사로그
│   ├── compensation.py    # do/undo 실행기, 보상 실패 → MANUAL_REQUIRED
│   ├── scheduler.py       # 에이전트별 순찰 (회차 키)
│   └── api.py             # /agents/{name}/... 공통 라우터
├── agents/                # 가구: 각자 자기 폴더만 수정
│   ├── __init__.py        # AGENTS = [DogAgent(), FridgeAgent(), WorkoutAgent()]
│   ├── dog/               # graph.py, state.py, rules.py, prompts.py
│   ├── fridge/
│   └── workout/           # graph.py, state.py, rules.py (3일 경보·슬롯 선택), prompts.py
├── adapters/              # 외부 도구 어댑터 (공유)
│   ├── public_data.py     # 국토부 실거래가·건축물대장, 식약처
│   ├── calendar.py        # Google Calendar (일정 읽기·쓰기)
│   ├── todo/              # 할 일 앱 (교체 가능)
│   │   ├── port.py        # TodoPort 인터페이스
│   │   ├── todoist.py     # 기본 구현
│   │   └── house_todo.py  # 팀 자체 할 일 서비스 (만들면 추가)
│   └── kakao.py
├── web/                   # 3D 집 (React Three Fiber + drei)
│   └── agents/{name}/Model.jsx, Panel.jsx
└── tests/
    ├── platform/          # 가짜 에이전트로 승인·중복·보상·만료 검증
    ├── agents/{name}/     # 에이전트별 추출·판정 로직
    └── scenarios/         # T1~T8 (대표 Use Case)
```

### 규칙
1. **에이전트끼리 import 금지.** `agents/dog`는 `agents/fridge`를 모른다.
2. **플랫폼은 에이전트 이름을 모른다.** `registry`에 등록된 목록만 돈다.
3. **외부 쓰기는 반드시 `Action`(do/undo/verify)으로만.** 에이전트가 어댑터를 직접 호출해 쓰지 않는다. 그래야 승인·감사·보상이 자동으로 붙는다.
4. **외부 변경 전에는 반드시 `ctx.request_approval`.** 승인 전 쓰기 금지.
5. **중요한 분기(위험 등급, 폐기 판정 등)는 규칙 코드.** LLM은 추출·문장 작성만.

---

## 3. 에이전트 계약 (`platform/contract.py`)

```python
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

@dataclass
class Action:
    """외부 쓰기 하나. 승인 후에만 실행되고, 실패 시 역순으로 undo된다."""
    name: str                                  # "calendar.create_event"
    do: Callable[[dict], str]                  # params -> external_id
    undo: Callable[[str], None]                # external_id -> None (보상)
    verify: Callable[[str], bool]              # external_id -> 실제 반영됐는지 재조회
    find_existing: Callable[[str], str | None] # business_key -> 이미 있으면 external_id (중복 방지)

@dataclass
class ApprovalCard:
    """카톡 카드와 확인 페이지에 보일 내용. 되돌릴 수 없으니 요약만."""
    title: str                                 # "천호동 OO빌라 · 위험"
    summary: list[str]                         # 근거 2~3줄, 주소는 동 단위까지
    planned: list[str]                         # "토 11:00 집보기 일정 생성"
    approve_label: str = "진행"
    reject_label: str = "멈춤"

class Agent(Protocol):
    name: str                                  # "dog"
    title: str                                 # "전세사기 탐지견"
    schedule: str | None                       # "*/5 * * * *" 또는 None

    def collect(self) -> list[dict]: ...                 # 새로 처리할 대상
    def business_key(self, item: dict) -> str: ...       # 업무 키 (중복 방지)
    def build_graph(self, ctx: "PlatformContext"): ...   # LangGraph StateGraph
    def approval_card(self, state: dict) -> ApprovalCard: ...
    def actions(self) -> dict[str, Action]: ...          # 허용된 쓰기 목록
```

### 할 일 어댑터 (`adapters/todo/port.py`)

할 일 앱은 바뀔 수 있어서 에이전트는 구현이 아니라 인터페이스만 씁니다. `TODO_PROVIDER` 값으로 구현을 고릅니다.

```python
class TodoPort(Protocol):
    def create(self, title: str, due: str | None, key: str) -> str: ...   # key = run_id 표식, external_id 반환
    def delete(self, task_id: str) -> None: ...                           # 보상
    def get(self, task_id: str) -> dict | None: ...                       # verify
    def find_by_key(self, key: str) -> str | None: ...                    # 중복 방지 (find_existing)
    def completed_since(self, since: str) -> list[dict]: ...              # 완료 체크 → 운동 기록

# adapters/todo/todoist.py   TodoistTodo(TodoPort)    기본
# adapters/todo/house_todo.py HouseTodo(TodoPort)     팀 자체 할 일 서비스를 만들면 추가
```

- 자체 서비스는 외부 도구 3종에 들어가지 않을 수 있음 → 튜터님 확인 전까지 기본은 Todoist
- 실서비스의 비공개 API를 분석해 호출하지 않음. 외부 서비스는 공식 공개 API만

## 4. 플랫폼 컨텍스트 (`platform/runner.py`)

```python
@dataclass
class PlatformContext:
    audit: "Audit"                      # ctx.audit.log(node=..., event=..., data=...)
    request_approval: Callable          # interrupt() + 카톡 승인 요청 카드 발송
    execute: Callable                   # actions를 순서대로 실행, 실패 시 역순 undo → verify
    notify: Callable                    # 마지막 알림 (outbox 경유, 실패해도 롤백 없음)
```

### 에이전트 그래프 예시 (탐지견)

```python
def build_graph(ctx):
    g = StateGraph(DogState)
    g.add_node("extract", extract_listing)     # LLM 구조화 추출 + 스키마 검증
    g.add_node("check", check_risk)            # 공공데이터 조회 + 규칙 판정
    g.add_node("approve", ctx.request_approval)
    g.add_node("apply", lambda s: ctx.execute(s, ["calendar.create_event", "todo.create_task"]))
    g.add_node("notify", ctx.notify)
    # extract → check → approve → (승인) apply → notify / (거절) END
    return g
```

### 에이전트 그래프 예시 (작심삼일 햄스터)

```python
def build_graph(ctx):
    g = StateGraph(WorkoutState)
    g.add_node("collect", collect_week)        # 등록 종목, 7일 기록, 캘린더 일정, 완료한 할 일
    g.add_node("extract", classify_sessions)   # LLM: 캘린더 제목·메모 → {activity, minutes, date} + 스키마 검증
    g.add_node("decide", decide_nudge)         # 규칙: 3일 공백 / 주간 목표 미달 → 빈 시간·종목 선택
    g.add_node("approve", ctx.request_approval)
    g.add_node("apply", lambda s: ctx.execute(s, ["calendar.create_event", "todo.create_task"]))
    g.add_node("notify", ctx.notify)
    # collect → extract → decide → (순항) END[SKIPPED] / (경보) approve → (승인) apply → notify / (거절) END
    return g
```

```mermaid
flowchart LR
  S[08:30 스케줄] --> C[수집: 종목·7일 기록·캘린더·완료 할 일]
  C --> E[LLM 분류·추출 + 스키마 검증]
  E -->|검증 실패 2회| F[FAILED]
  E --> D{규칙: 3일 공백 또는 주간 미달?}
  D -->|아니오| K[SKIPPED, 알림 없음]
  D -->|예| A[승인 대기 · 카톡 카드]
  A -->|거절| R[REJECTED]
  A -->|24시간 무응답| X[EXPIRED]
  A -->|승인| P[Calendar 일정 생성]
  P --> T[할 일 생성]
  T -->|성공| V[재조회 → SUCCEEDED → 카톡 완료]
  T -->|실패| U[일정 삭제 → COMPENSATED]
  U -->|삭제도 실패| M[MANUAL_REQUIRED]
```

| 판단 규칙 | 내용 |
| --- | --- |
| 3일 경보 | 마지막 운동 뒤 3일째까지 기록 없음 |
| 주간 목표 | 종목별 또는 전체 주 N회 |
| 예약형 (PT·필라테스) | 캘린더 예약을 운동으로 세고 새 일정 제안 안 함 |
| 자율형 / 긴 운동 | 빈 시간 30~60분 / 주말 반나절 |
| 종목 고르기 | 가장 오래 안 한 종목부터 |
| 하루 한 번 | business_key = 날짜 (`workout:2026-12-22`) |

---

## 5. 상태와 저장소

| 항목 | 규칙 |
| --- | --- |
| thread_id | `"{agent}:{business_key}"` (예: `dog:천호동-OO빌라-29000`) → 같은 Checkpointer에서도 섞이지 않음 |
| BaseState (플랫폼 관리) | `run_id`, `agent`, `status`, `approval`, `completed_actions`, `external_ids`, `errors`, `retry_count`, `compensation` |
| 에이전트 상태 | BaseState 상속 후 추가 (dog: `listing`, `risk` / workout: `activities`, `sessions`, `last_done`, `plan` / fridge: `items`) |
| DB 테이블 | 공용 `runs`, `approvals`, `outbox`, `audit` + `agent` 컬럼으로 구분 |

### 상태 전이 (공통)
`RECEIVED → VALIDATED → PLANNED → WAITING_APPROVAL → EXECUTING → SUCCEEDED`
분기: `REJECTED · EXPIRED · FAILED · COMPENSATING · COMPENSATED · MANUAL_REQUIRED`

---

## 6. 공통 정책 (플랫폼이 보장)

| 항목 | 정책 |
| --- | --- |
| 승인 | 외부 쓰기는 항상 승인. 카톡 카드 → 확인 페이지 → POST로만 승인 (1회용·24시간 서명 토큰) |
| 승인 만료 | 24시간 → `EXPIRED`, 외부 변경 없음 |
| 카톡 발송 | 기본 즉시, 23:00~08:00은 08:00에 모아서. 요약만, 주소는 동 단위 |
| 중복 | 같은 business_key 진행 중이면 새 실행 없음. 쓰기 전 `find_existing`으로 조회 |
| timeout | 쓰기 timeout은 실패로 단정하지 않고 `find_existing`으로 확인 후 판단, 불확실하면 `MANUAL_REQUIRED` |
| 보상 | 완료된 Action을 역순 undo → verify. 보상 실패 시 `MANUAL_REQUIRED` + runbook 기록 |
| 통지 실패 | 롤백 없음. 감사로그 기록, 최대 3회 재시도 |
| LLM 예산 | 실행 1건당 최대 3회 호출 |
| 감사로그 | run_id별 JSONL, KST 시각, 노드, 상태 전이, Action, external_id, 승인자, 오류, 보상 |

---

## 7. API

| 경로 | 설명 |
| --- | --- |
| `GET /agents` | 등록된 에이전트 목록 (3D 집이 가구 배치에 사용) |
| `POST /agents/{name}/trigger` | 사용자 입력으로 실행 시작 (지역, 운동 기록 등) |
| `GET /agents/{name}/runs` | 실행 목록과 상태 |
| `GET /agents/{name}/runs/{run_id}` | 실행 상세 (타임라인, 감사로그 요약) |
| `GET /approvals/{run_id}?t=토큰` | 확인 페이지 (열기만으로는 승인 안 됨) |
| `POST /approvals/{run_id}/decision` | 승인·거절 (토큰·상태 검증 후 재개) |

---

## 8. 프론트 (`web/`)

- `GET /agents`로 목록을 받아 가구 배치
- 가구마다 `Model.jsx`(3D 물체, 클릭 시 카메라 이동·애니메이션)와 `Panel.jsx`(에이전트 화면) 두 파일
- 패널은 `/agents/{name}/...` API만 호출. 다른 에이전트 패널을 import하지 않음
- 프로토타입: React Three Fiber + drei, 기본 도형 → 이후 GLB 모델로 교체
- 디자인 레퍼런스: 닌텐독스, 보스베이비 (분위기만, 캐릭터·에셋 복제 금지)

---

## 9. 테스트 전략

| 범위 | 내용 |
| --- | --- |
| 플랫폼 | 가짜 에이전트(FakeAgent)로 승인·거절·만료·중복·timeout·보상 성공/실패 검증 → 세 에이전트 공통 보장 |
| 에이전트 | 각자 추출·판정 로직 단위 테스트 (LLM은 스텁) |
| 시나리오 | 대표 Use Case로 T1~T8 (실제 호출 / 오류 주입 구분 기록) |

---

## 10. 일정 (안)

| 일차 | 플랫폼 | 에이전트 |
| --- | --- | --- |
| 1 | `contract.py`, FakeAgent, 감사로그 | API 키 신청, 각자 추출·판정 로직을 함수로 |
| 2 | runner(interrupt·재개), approvals, outbox | 어댑터 기본 호출, 업무 키 정의 |
| 3 | compensation, scheduler, api | 계약에 맞춰 각 에이전트 꽂기 |
| 4 | 플랫폼 테스트 통과 | 대표 Use Case T1~T6 |
| 5 | 3D 집 ↔ API 연결 | T7~T8, 나머지 에이전트 시나리오 2~3개 |
| 6 | 문서·재현·발표 | |

---

## 11. 미정 사항

- [ ] 대표 Use Case 확정 (탐지견 추천)
- [ ] 필수 외부 도구 3종 확정 (탐지견: 공공데이터포털 + Google Calendar + 할 일 앱 / 햄스터: Google Calendar + 할 일 앱 + 카카오톡)
- [ ] 할 일 앱 확정: Todoist 또는 팀 자체 서비스 (자체 서비스가 외부 도구로 인정되는지, Google Tasks를 Calendar와 다른 1종으로 보는지 튜터님 확인)
- [ ] 4종 이상 사용 가능 여부 튜터님 확인
- [ ] 플랫폼 모듈별 담당자 (승인·카톡 / 감사·스케줄러 / 보상·어댑터)
- [ ] 냉장고 지킴이 펭귄의 HITL 지점과 외부 쓰기 정의
- [ ] 작심삼일 햄스터: 운동 종목 등록 화면, 방해 금지와 08:30 스케줄 충돌 여부
