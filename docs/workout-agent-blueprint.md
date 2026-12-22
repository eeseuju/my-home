# 운동 에이전트 설계 블루프린트

Dec 22, 2026 · @myungji

> 캐릭터 이름(햄스터, 글로비 등)은 바뀔 수 있어서 이 문서는 **운동 에이전트**로 부릅니다. 코드 이름은 `workout`입니다.

## 개요

운동 에이전트는 헬스장에서 부위별 분할로 운동하는 사람이 **작심삼일로 끝나지 않게** 돕습니다. 우리 웹에 남긴 운동 기록을 매일 아침 확인하다가, 3일째 기록이 없거나 주간 목표에 뒤처질 때만 빈 시간에 운동을 제안합니다. 승인하면 캘린더 일정을 만들고, 헬스장에서 보면서 따라 할 **루틴 카드**를 메신저로 보냅니다.

| 항목 | 내용 |
| --- | --- |
| 에이전트 이름 | `workout` (운동 에이전트) |
| 사용자 | 헬스장 부위별 분할(상체·하체·유산소·코어) 운동을 하는 1인 |
| 트리거 | 매일 08:30 KST 스케줄 |
| 기록 입력 | 우리 웹에서 직접 입력 (부위 버튼 + 자유 텍스트) |
| LLM 역할 | 자유 텍스트 기록 → 운동·세트·횟수·무게 **구조화 추출** (스키마 검증) |
| 판단 | 규칙 코드 (3일 공백, 주간 목표, 빠진 부위, 날씨 → 유산소 형태) |
| 외부 도구 3종 | Open-Meteo 날씨 예보 (읽기), 캘린더 (쓰기, 기본 Google), 메신저 (쓰기, 테스트 Discord) |
| 승인 후 외부 변경 | 캘린더 운동 일정 생성, 메신저 루틴 카드 게시 |
| 내부 저장소 | Neon (팀 공용 DB, `workout_*` 테이블). 외부 도구 수에 포함하지 않음 |

**목표**

- 잘하고 있을 때는 말을 걸지 않는다
- 승인 전에는 캘린더와 메신저에 아무것도 만들지 않는다
- 중간에 실패하면 만든 것을 되돌리고, 되돌리지 못하면 사람에게 넘긴다
- 기록할 동기는 잔소리가 아니라 친밀도·간식 보상으로 만든다

**범위 밖**

- 운동 강도·무게 **추천** (루틴 카드는 지난번 기록을 보여 줄 뿐 새 무게를 정하지 않음)
- 체성분 실데이터, 웨어러블·건강 앱 연동
- 다른 에이전트를 직접 호출하는 협업 (냉장고와는 Neon 데이터로만 연결)
- 여러 사용자 (1인용)

## 실제 사용 시나리오

나(명지)의 일주일을 따라가며 운동 에이전트를 어떻게 쓰는지 보여 줍니다. 발제 기간에는 같은 흐름을 테스트 캘린더, 테스트 디스코드 채널, 가상 기록으로 시연합니다.

### 0. 처음 설정 (한 번만)

우리 웹에서 운동 글로비에게 설정합니다.

- 분할: 상체 / 하체 / 유산소 / 코어, 주간 목표 **3회**
- 운동하기 좋은 시간: 평일 18:00\~22:00, 주말 09:00\~13:00
- 위치: 사는 동네 (날씨 예보 좌표로만 사용)
- 키 165cm (BMI 계산용, 한 번만)
- 루틴 카드를 받을 디스코드 채널 연결

### 1. 월요일 저녁: 운동하고 기록하기

헬스장에서 상체를 하고 와서, 우리 웹에서 **상체** 버튼을 누르고 이렇게 적습니다.

```text
벤치 5x5 60, 랫풀 4x10 45, 덤벨숄더 3x12 12
```

- 저장하는 순간 **간식 +1**을 받습니다. 운동 글로비에게 간식을 주면 친밀도가 오릅니다.
- 이 글은 원문 그대로 Neon에 저장됩니다. 구조화는 다음 날 아침 실행에서 LLM이 합니다.

### 2. 화·수요일: 아무것도 안 함

야근으로 이틀 동안 운동을 못 했고, 기록도 없습니다. 에이전트는 화·수 아침에 실행되지만 아직 공백이 3일이 안 돼서 **조용히 끝납니다** (SKIPPED, 알림 없음).

### 3. 목요일 08:30: 제안이 온다

마지막 운동(월)에서 3일째라 에이전트가 깨어납니다.

1. Neon에서 지난 기록을 읽습니다. 월요일 기록 "벤치 5x5 60…"은 화요일 아침 실행에서 이미 LLM이 구조화하고 wger 운동 사전으로 검증해 두었습니다.
2. 규칙: 3일 공백 → 제안 필요. 이번 주 안 한 부위는 하체·유산소·코어 → **하체** 선택
3. 캘린더를 읽어 오늘 19:00\~20:00이 비어 있는 것을 찾습니다.
4. 19:00 날씨 예보를 봅니다. 하체는 실내라 날씨와 무관하고, 폭설·한파도 아닙니다.
5. 승인함에 카드가 올라오고, 플랫폼이 "확인해 주세요" 알림을 보냅니다.

```text
🏋️ 3일째 기록이 없어요 · 이번 주 1/3회
오늘 19:00 하체 60분, 어때요?

만들 것
- 캘린더: 19:00~20:00 "하체 60분"
- 디스코드: 오늘의 루틴 카드

[넣어 줘]  [가볍게 30분만]  [오늘은 쉴래 ▾ 피곤 / 바쁨 / 아픔]
```

### 4. 승인하면

**넣어 줘**를 누르면 같은 실행이 이어서 돌아갑니다.

- 캘린더에 "하체 60분" 일정이 생깁니다.
- 디스코드에 루틴 카드가 올라옵니다. 저녁에 헬스장에서 폰으로 이걸 보면서 운동합니다.

```text
🏋️ 오늘의 루틴 · 하체 · 19:00 (60분)
지난번 하체 (12/15)
- 스쿼트 5×5 70kg
- 레그프레스 4×12 120kg
- 루마니안 데드리프트 3×10 50kg
날씨: 운동 시간 맑음 · 실내 운동이라 영향 없음
```

- 운동 후 기록하면 간식 +1을 받습니다.

### 5. 만약 목요일에 너무 피곤했다면

제안을 받았지만 쉬고 싶은 날이면 **오늘은 쉴래 → 피곤**을 누릅니다.

- 실행은 변경 없이 끝납니다 (REJECTED). 캘린더와 디스코드에는 아무것도 생기지 않습니다.
- "목요일, 피곤"이라는 거절 이유가 남습니다. 3단계에서 실패 패턴 학습의 재료가 됩니다.
- 그날은 더 묻지 않고, 다음 날 아침 실행이 다시 판단합니다.

### 6. 일요일: 비 오는 날 유산소

목요일에 하체를 해서 이번 주 2/3회입니다. 금·토요일에는 아직 남은 요일이 있어 조용하다가, 일요일 아침에 "남은 1회 ≥ 남은 요일 1일"이 되어 **주간 미달**로 깨어납니다. 이번 주에 안 한 유산소를 골라 10:00을 제안하는데, 10시 예보가 **비**라서 야외 러닝 대신 **헬스장 런닝머신 30분**으로 제안합니다. 루틴 카드에도 "비 예보 → 런닝머신"이 적힙니다.

> 폭설·한파 예보라면 헬스장 대신 **홈트**를 제안합니다. 부위별로 정해 둔 맨몸 운동 템플릿을 보여 줍니다.

### 7. 다음 주: 잘하고 있는 주

월·수·금에 꾸준히 기록해서 주간 목표 3회를 채웠습니다. 에이전트는 이번 주에 **한 번도 말을 걸지 않습니다.** 대신 글로비가 진화하고 주간 기록이 쌓입니다.

### 8. 가끔: 몸무게 기록

체중계에 올라간 날 우리 웹에 몸무게를 적습니다. BMI는 코드로 계산해 Neon에 저장합니다.

- **월간 어워즈:** 운동 횟수, 부위 균형, 몸무게 변화를 보여 줍니다.
- **냉장고 연결:** 냉장고 지킴이가 레시피를 고를 때 "오늘 하체 운동함", 몸무게 추세를 참고합니다. 냉장고가 Neon에서 읽어 가고, 운동 에이전트가 냉장고를 부르지는 않습니다.
- BMI는 LLM, 디스코드 카드, 감사로그 원문에 남기지 않습니다.

### 9. 기록을 잘못 쓴 날

"벤치 5x5 600"처럼 말이 안 되는 무게를 적었습니다. 다음 날 아침 LLM 추출 결과가 검증 범위(0\~500kg)를 벗어나고, 2번 다시 시도해도 실패합니다.

- 그날 실행은 쓰기 없이 **FAILED**로 끝납니다 (T3).
- 우리 웹의 그 기록에 "확인이 필요해요" 표시가 뜨고, 고치면 다음 실행에서 다시 읽습니다.

## 집과의 경계

운동 에이전트는 **무엇을 판단하고 무엇을 만들지**만 정하고, 승인·알림·실행·되돌리기·기록은 플랫폼이 `ctx`로 제공합니다. 에이전트 코드는 어댑터를 직접 호출해 쓰지 않고, 다른 에이전트를 import하지 않습니다.

```mermaid
flowchart LR
  subgraph Agent["agents/workout (내가 만드는 것)"]
    COL[collect<br/>무엇을 읽을지]
    GRAPH[build_graph<br/>어떻게 판단할지]
    CARD[approval_card<br/>뭐라고 물을지]
    ACT[actions<br/>무엇을 바꾸고 어떻게 되돌릴지]
  end
  subgraph Platform["platform (공통)"]
    SCH[scheduler<br/>08:30 깨우기]
    RUN[runner<br/>멈춤·재개 Checkpointer]
    APR[approvals<br/>승인함 + 승인 API]
    OUT[outbox<br/>승인·결과 알림]
    CMP[compensation<br/>do → undo → verify]
    AUD[audit<br/>감사로그]
  end
  subgraph Adapters["adapters (공용, 교체 가능)"]
    WEA[weather/ Open-Meteo]
    CAL[calendar/ CalendarPort]
    MSG[messenger/ MessengerPort]
  end
  DB[(Neon<br/>workout_* 테이블)]
  SCH --> RUN --> GRAPH
  GRAPH -- ctx.request_approval --> APR
  GRAPH -- ctx.execute --> CMP
  GRAPH -- ctx.notify --> OUT
  GRAPH -- ctx.audit --> AUD
  CARD --> APR
  ACT --> CMP
  COL --> DB & CAL & WEA
  CMP --> CAL & MSG
```

| 내가 만드는 것 (`agents/workout/`) | 플랫폼이 주는 것 (`ctx`) |
| --- | --- |
| 수집: Neon 기록, 캘린더 빈 시간, 날씨 예보 | 스케줄 실행, 같은 날 중복 실행 방지 |
| LLM 추출 프롬프트와 출력 스키마 | 멈춤과 같은 실행 재개 (Checkpointer) |
| 판단 규칙 (공백, 목표, 부위, 날씨, 슬롯) | 승인함 화면, 승인·거절 API, 24시간 만료 |
| 승인 카드 문구, 루틴 카드 문구 | 승인 대기·결과 알림, 방해 금지 23:00\~08:00 |
| Action 목록 (일정 생성·삭제, 카드 게시·삭제) | 순서 실행, 실패 시 역순 되돌리기, 재조회 |
| 우리 웹 Panel (기록 입력, 이번 주 현황, 몸무게) | 감사로그 (상태 전이, 외부 ID, 승인자, 오류) |

**플랫폼 알림과 메신저 쓰기는 다릅니다.** 둘 다 메신저로 나갈 수 있지만 역할이 다릅니다.

| | 플랫폼 알림 (outbox) | 운동 에이전트의 루틴 카드 (Action) |
| --- | --- | --- |
| 언제 | 승인 대기, 결과 통지 | **승인 후** 실행 단계 |
| 내용 | "확인해 주세요", "완료됐어요" | 오늘의 루틴 (업무 결과물) |
| 실패하면 | 재시도, 감사로그 | **보상 대상** (삭제) |
| 외부 도구 증빙 | 아님 | 해당 |

## 전체 흐름

하루 한 번 깨어나서, 말을 걸 이유가 없으면 조용히 끝나고, 이유가 있을 때만 멈춰서 승인을 기다립니다.

```mermaid
flowchart TD
  T([08:30 스케줄]) --> C[collect<br/>Neon 기록 · 캘린더 일정 · 프로필]
  C -->|읽기 실패, 재시도 2회 후| F1([FAILED · 쓰기 없음])
  C --> E[extract<br/>새 기록을 LLM으로 구조화]
  E -->|검증 실패, 재시도 2회 후| F2([FAILED · 쓰기 없음 · 기록에 확인 필요 표시])
  E --> D{decide<br/>목표 달성? 3일 공백? 주간 미달?}
  D -->|말 걸 이유 없음| S1([SKIPPED · 알림 없음])
  D -->|제안 필요| P[plan<br/>부위 · 빈 시간 · 날씨 예보]
  P -->|빈 시간 없음| S2([SKIPPED · 알림 1건])
  P --> A[[승인 대기 · interrupt]]
  A -->|쉴래 + 이유| R([REJECTED · 변경 없음])
  A -->|24시간 무응답| X([EXPIRED · 변경 없음])
  A -->|넣어 줘 / 가볍게| CAL[캘린더 일정 생성]
  CAL --> MSG[루틴 카드 게시]
  MSG -->|성공| VF[재조회 확인]
  VF --> OK([SUCCEEDED · 결과 알림])
  MSG -->|실패| U[일정 삭제 → 재조회]
  U -->|성공| CP([COMPENSATED · 실패 알림])
  U -->|실패| M([MANUAL_REQUIRED · 수동 확인 알림])
```

1. **collect**: 프로필(분할, 주간 목표, 선호 시간대, 위치), 지난 14일 기록, 오늘·내일 캘린더 일정을 읽습니다.
2. **extract**: 아직 구조화하지 않은 기록 원문을 LLM이 운동 목록으로 바꾸고, 스키마와 wger 운동 사전으로 검증합니다.
3. **decide**: 규칙으로 말을 걸지 정합니다.
4. **plan**: 부위를 고르고, 빈 시간을 찾고, 그 시간의 날씨 예보로 장소·형태를 정합니다.
5. **approve**: 플랫폼이 실행을 멈추고 승인함에 카드를 올립니다.
6. **apply**: 승인 후 같은 실행이 이어서 캘린더 일정과 루틴 카드를 만듭니다.
7. **notify**: 재조회로 확인한 결과를 알립니다.

## 그래프 노드 상세

외부를 바꾸는 노드는 `apply` 하나뿐입니다. 그 앞의 노드는 읽기만 해서 실패해도 되돌릴 것이 없습니다.

| 노드 | 하는 일 | 읽는 State | 쓰는 State | 외부 호출 | 실패하면 |
| --- | --- | --- | --- | --- | --- |
| `collect` | 프로필·기록·캘린더 일정 수집 | `run_date` | `profile`, `raw_logs`, `sessions`, `events` | Neon 읽기, 캘린더 읽기 | 읽기 재시도 2회 → FAILED |
| `extract` | 새 기록 원문 → 운동 목록 | `raw_logs`, `catalog` | `sessions`, `parse_errors` | LLM (재시도 포함 최대 3회) | 검증 실패 2회 재시도 → FAILED |
| `decide` | 목표 달성·3일 공백·주간 미달 판단 | `sessions`, `profile` | `nudge` (`none`, `gap`, `behind`), `last_done` | 없음 | 순수 함수라 외부 실패 없음 |
| `plan` | 부위·슬롯·날씨 형태 결정 | `nudge`, `sessions`, `events`, `profile` | `plan` | 날씨 예보 읽기 | 빈 시간 없음 → SKIPPED / 날씨 실패 → 재시도 2회 → FAILED |
| `approve` | `ctx.request_approval(card)`로 멈춤 | `plan` | `approval` | 플랫폼 알림 | 거절 → REJECTED, 24시간 → EXPIRED |
| `apply` | `ctx.execute(['calendar.create_event', 'messenger.post_card'])` | `plan`, `run_id` | `external_ids`, `completed_actions` | 캘린더 쓰기, 메신저 쓰기 | 역순 되돌리기 → COMPENSATED / MANUAL\_REQUIRED |
| `notify` | 결과 알림 | `status`, `plan` | 없음 | 플랫폼 알림 | 롤백 없음, 재시도 3회, 감사로그 기록 |

## 상태 모델과 상태 전이

`WorkoutState`는 플랫폼의 `BaseState`를 상속합니다. thread\_id는 `workout:{YYYY-MM-DD}`라서 하루에 실행이 하나뿐입니다.

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `run_date` | 날짜 (KST) | 실행일, 업무 키 |
| `profile` | Profile | 분할 목록, 주간 목표, 선호 시간대, 위치 좌표 |
| `raw_logs` | 기록 원문 목록 | 아직 구조화하지 않은 기록 (`parse_status = pending`) |
| `sessions` | Session 목록 | 구조화된 지난 14일 운동 |
| `parse_errors` | 오류 목록 | 검증 실패 내용 (T3 증빙) |
| `events` | 일정 목록 | 오늘·내일 캘린더 일정 (빈 시간 계산용) |
| `last_done` | 날짜 또는 없음 | 마지막 운동일 |
| `nudge` | `none` / `gap` / `behind` | 판단 결과 |
| `plan` | Plan 또는 없음 | 제안할 부위·시각·분·장소·날씨 요약 |
| `approval` | 결정 | `approved`, `approved_light`, `rejected`(이유 포함), `expired` |

`BaseState`가 주는 필드: `run_id`, `agent`, `status`, `completed_actions`, `external_ids`, `errors`, `retry_count`, `compensation`

```mermaid
stateDiagram-v2
  [*] --> RECEIVED: 08:30 스케줄
  RECEIVED --> VALIDATED: 수집 + 추출 검증 통과
  RECEIVED --> FAILED: 읽기 실패 / 검증 2회 실패
  VALIDATED --> SKIPPED: 말 걸 이유 없음
  VALIDATED --> PLANNED: 3일 공백 또는 주간 미달
  PLANNED --> SKIPPED: 빈 시간 없음
  PLANNED --> FAILED: 날씨 읽기 실패
  PLANNED --> WAITING_APPROVAL: interrupt + 알림
  WAITING_APPROVAL --> REJECTED: 쉴래
  WAITING_APPROVAL --> EXPIRED: 24시간 무응답
  WAITING_APPROVAL --> EXECUTING: 넣어 줘 / 가볍게 (같은 thread 재개)
  EXECUTING --> SUCCEEDED: 일정 + 카드 생성, 재조회 확인
  EXECUTING --> COMPENSATING: 카드 게시 실패
  COMPENSATING --> COMPENSATED: 일정 삭제 + 재조회
  COMPENSATING --> MANUAL_REQUIRED: 삭제도 실패
  SKIPPED --> [*]
  SUCCEEDED --> [*]
  REJECTED --> [*]
  EXPIRED --> [*]
  COMPENSATED --> [*]
  MANUAL_REQUIRED --> [*]
  FAILED --> [*]
```

- `SKIPPED`는 발제의 권장 상태 목록에 없어서 팀 합의가 필요합니다. 합의가 안 되면 실행을 만들지 않고 감사로그에만 남깁니다.
- "가볍게"는 수정 후 승인입니다. 분을 줄인 `plan`으로 다시 검증한 뒤 실행합니다.

## 데이터 모델 (Neon)

진실은 Neon 하나입니다. 판단은 모두 Neon에서 읽고, 외부 도구에 적은 내용을 다시 판단에 쓰지 않습니다.

```mermaid
erDiagram
  WORKOUT_PROFILE ||--o{ WORKOUT_LOG : "남김"
  WORKOUT_LOG ||--o{ WORKOUT_SESSION_ITEM : "구조화"
  EXERCISE_CATALOG ||--o{ WORKOUT_SESSION_ITEM : "검증 기준"
  WORKOUT_PROFILE ||--o{ BODY_METRIC : "기록"
  WORKOUT_PROFILE {
    string split "상체,하체,유산소,코어"
    int weekly_goal "3"
    string windows "평일 18-22, 주말 9-13"
    float lat "날씨 좌표"
    float lon "날씨 좌표"
    int height_cm "BMI 계산용"
  }
  WORKOUT_LOG {
    string id PK
    string category "사용자가 누른 부위 버튼"
    string raw_text "벤치 5x5 60"
    date done_on
    string parse_status "pending, ok, needs_review"
  }
  WORKOUT_SESSION_ITEM {
    string log_id FK
    int exercise_id FK "wger ID"
    int sets "1-20"
    int reps "1-100"
    float weight_kg "0-500"
    int minutes "1-600"
  }
  EXERCISE_CATALOG {
    int exercise_id PK "wger ID"
    string name_en
    string aliases_ko "벤치, 벤치프레스"
    string category "상체, 하체, 유산소, 코어"
  }
  BODY_METRIC {
    date measured_on
    float weight_kg
    float bmi "코드로 계산"
  }
```

- `EXERCISE_CATALOG`는 wger의 운동·근육 목록을 미리 받아 저장(seed)하고, 한국어 줄임말 별칭을 붙입니다. 실행 중에 wger를 부르지 않으므로 외부 도구 수에 넣지 않습니다.
- 승인 결정과 거절 이유는 플랫폼 승인 테이블에 남습니다. 3단계 학습은 이 기록과 실제 운동 기록을 함께 읽습니다.
- 냉장고 지킴이에게는 읽기 전용 뷰(오늘 운동 부위, 몸무게 추세)만 공개합니다. 필드는 냉장고 담당과 합의합니다.

## LLM 추출과 검증

LLM은 "이 기록에 어떤 운동을 몇 세트, 몇 회, 몇 kg 했는지"만 답합니다. 부위는 사용자가 누른 버튼이 기준이고, LLM은 정하지 않습니다.

**입력:** 기록 원문, 기록 ID, 사용자가 고른 부위, 그 부위의 사전 항목(ID, 영어 이름, 한국어 별칭)

**출력 스키마**

| 필드 | 규칙 |
| --- | --- |
| `log_id` | 입력에 있던 기록 ID만 허용 |
| `items[].exercise_id` | `EXERCISE_CATALOG`에 있는 wger ID만 허용. 없는 운동을 만들어 내면 실패 |
| `items[].sets` | 1\~20 또는 없음 |
| `items[].reps` | 1\~100 또는 없음 |
| `items[].weight_kg` | 0\~500 또는 없음 |
| `items[].minutes` | 1\~600 또는 없음 (유산소) |
| 항목마다 | `sets`·`reps`·`minutes` 중 하나는 있어야 함 |

**실패 처리**

- 실패하면 오류 내용을 붙여 2회 재시도하고, 그래도 실패하면 실행을 FAILED로 끝냅니다. 쓰기는 하지 않습니다 (T3).
- 실패한 기록은 `needs_review`로 표시해 우리 웹에서 고칠 수 있게 합니다.
- 기록 원문에는 개인 일정이 들어가지 않지만, 발제 기간에는 가상 기록만 씁니다. 몸무게·BMI는 LLM에 보내지 않습니다.

## 판단 규칙

판단은 모두 `agents/workout/rules.py`의 순수 함수이고 LLM을 부르지 않습니다. 같은 입력과 날짜를 주면 같은 답이 나오므로 pytest로 끝까지 시험할 수 있습니다.

**말을 걸지 (decide)** · 위에서부터 먼저 맞는 규칙이 이깁니다.

| 순서 | 규칙 | 기준 | 결과 |
| --- | --- | --- | --- |
| 1 | 주간 목표 달성 | 이번 주(월요일 시작) 운동한 날 수 ≥ 주간 목표 | `none` |
| 2 | 3일 공백 | 오늘 − 마지막 운동일 ≥ 3일 | `gap` |
| 3 | 주간 미달 | 남은 횟수 ≥ 남은 요일 수 (오늘 포함) | `behind` |
| 4 | 그 외 | | `none` |
| - | 처음 쓰는 사람 | 기록이 하나도 없음 | 설정한 날을 마지막 운동일로 봄 |
| - | 하루 한 번 | 같은 날짜의 실행이 이미 있음 | 새 실행 없음 (플랫폼이 막음, T4) |

**무엇을, 언제, 어디서 (plan)**

| 단계 | 규칙 |
| --- | --- |
| 부위 | 이번 주에 아직 안 한 부위 중 분할 목록 순서대로. 다 했으면 가장 오래 안 한 부위 |
| 시간 | 오늘 남은 선호 시간대 → 내일 순서로, 기존 일정과 30분 띄운 빈 칸. 방해 금지 시간 제외 |
| 길이 | 근력 60분, 유산소 30분. "가볍게"는 절반 |
| 날씨 | 그 시각의 시간별 예보로 장소·형태 결정 (아래 표) |

**날씨 → 장소·형태**

| 예보 (제안 시각) | 근력 (상체·하체·코어) | 유산소 |
| --- | --- | --- |
| 맑음·흐림 | 헬스장 | 야외 러닝 |
| 비 (강수 ≥ 0.5mm/h) | 헬스장 | 헬스장 런닝머신 |
| 폭설 (적설 ≥ 1cm/h) 또는 한파 (기온 ≤ −10°C) | **홈트** (부위별 맨몸 템플릿) | **홈트** |

- 임계값은 기본값이고, 팀·사용자 확인 후 바꿀 수 있게 설정값으로 둡니다.
- 모든 날짜·시각은 KST(Asia/Seoul)로 계산합니다.

## 외부 도구와 Action

서로 다른 외부 서비스 3종이고, 그중 2종(캘린더, 메신저)이 승인 후 외부 상태를 바꿉니다. 승인 후 쓰기는 플랫폼 보상 실행기가 순서대로 돌리다 실패하면 역순으로 `undo`합니다. 모든 쓰기에는 `run_id` 표식을 남깁니다.

| 도구 | 업무상 역할 | 읽기 | 쓰기 (승인 후) | 되돌리기 | 확인 | 인증 |
| --- | --- | --- | --- | --- | --- | --- |
| Open-Meteo | 제안 시각의 예보로 유산소 형태·홈트 결정 | 시간별 기온·강수·적설 | 없음 | 없음 | 응답 스키마 검증 | 없음 (키 불필요, CC BY 4.0 출처 표기) |
| 캘린더 (`CalendarPort`, 기본 Google) | 빈 시간 찾기, 운동 일정 | 오늘·내일 일정 | 운동 일정 1건 | 일정 삭제 | 일정 재조회 | 서비스 계정, 테스트 캘린더만 공유 |
| 메신저 (`MessengerPort`, 테스트 Discord) | 헬스장에서 볼 루틴 카드 | 없음 | 루틴 카드 1건 | 메시지 삭제 | 메시지 재조회 | 테스트 채널 웹훅 |

| 도구 | timeout | 재시도 가능 오류 | 쓰기 timeout 시 |
| --- | --- | --- | --- |
| Open-Meteo | 5초 | timeout, 5xx → 2회 | 해당 없음 (읽기) |
| 캘린더 | 10초 | 읽기만 timeout, 5xx, 429 → 2회 | `find_by_key(run_id)`로 먼저 확인 → 있으면 그 ID 사용, 없으면 1회 재시도, 불명확하면 MANUAL\_REQUIRED |
| 메신저 | 10초 | 읽기만 timeout, 5xx, 429 → 2회 | 웹훅은 메시지 검색이 안 됨 → 결과 불명확하면 MANUAL\_REQUIRED (한계로 문서화) |

**Action 목록** (실행 순서)

| Action | do | undo | verify | find\_existing |
| --- | --- | --- | --- | --- |
| `calendar.create_event` | 운동 일정 생성 → 일정 ID | 일정 삭제 | 일정 조회 | 업무 키(`run_id`)로 찾기 |
| `messenger.post_card` | 루틴 카드 게시 → 메시지 ID | 메시지 삭제 (삭제 불가 메신저는 정정 메시지) | 메시지 조회 | 메신저에 따라 다름 (Discord 웹훅은 미지원) |

- 순서는 캘린더 → 메신저입니다. 일정이 핵심이고, 카드는 일정을 바탕으로 만드는 결과물이라 뒤에 둡니다.
- 플랫폼 계약에서 `do`는 외부 ID를 돌려주고, 플랫폼이 그 ID를 `external_ids`와 감사로그에 남깁니다.

**교체 가능한 어댑터**

- `CalendarPort`: 일정 목록 읽기, 만들기, 지우기, 조회, 업무 키로 찾기. 업무 키를 어디에 숨길지는 어댑터가 정합니다. 예: Google은 `extendedProperties.private`, iPhone(CalDAV)은 설명 칸이나 커스텀 속성
- `MessengerPort`: 게시, 삭제, 조회, 그리고 **삭제 가능 여부**. Discord·Telegram은 삭제 가능, KakaoTalk 나에게 보내기는 삭제 불가라 정정 메시지로 보상합니다.
- 발제 기간에는 Google Calendar와 Discord만 구현하고, 다른 어댑터는 "추가하면 됨"으로 문서에 남깁니다.

## 승인 카드와 문구

승인은 플랫폼 승인함에서만 하고, 메신저 알림에는 요약만 넣습니다. 몸무게·BMI는 어떤 문구에도 넣지 않습니다.

**승인 카드**

| 칸 | 내용 |
| --- | --- |
| 제목 | 이번 주 N/목표회 · 마지막 운동 N일 전 |
| 이유 | "3일째 기록이 없어요" 또는 "목표까지 N번 남았어요", 이번 주 빠진 부위 |
| 만들 것 | 캘린더 "하체 60분" 19:00\~20:00, 디스코드 루틴 카드 |
| 날씨 | 제안 시각 예보와 그에 따른 장소 (예: 비 → 런닝머신) |
| 버튼 | 넣어 줘 / 가볍게 / 오늘은 쉴래 + 이유(피곤·바쁨·아픔) |

**알림 문구** (플랫폼 outbox)

| 때 | 문구 |
| --- | --- |
| 승인 대기 | 🏋️ 운동 제안이 있어요. 우리 웹에서 확인해 주세요. |
| 성공 | 🏋️ 오늘 19:00 하체 60분 넣었어요. 루틴 카드도 보냈어요! |
| 빈 시간 없음 | 🏋️ 이번엔 빈 시간이 없어서 제안을 쉬어요. |
| 되돌림 (COMPENSATED) | 🏋️ 루틴 카드를 못 보내서 일정도 지웠어요. 바뀐 건 없어요. |
| 수동 확인 (MANUAL\_REQUIRED) | 🏋️ 일정을 지우지 못했어요. 캘린더에서 "하체 60분" 일정을 직접 확인해 주세요. |
| 거절·만료·순항 | 보내지 않음 (감사로그만) |

**말투 (2단계):** 플랫폼의 글로비 친밀도 값을 읽어 문구 템플릿 3벌 중 하나를 고릅니다. 낮으면 조심스럽게, 높으면 친근하게 말합니다. 문구는 템플릿이고 LLM으로 만들지 않습니다.

## 시퀀스: 승인 · 실행 · 보상

멈춘 실행은 Checkpointer에 저장돼 있고, 승인함에서 결정이 들어오면 같은 thread\_id로 이어서 돕니다.

```mermaid
sequenceDiagram
  autonumber
  participant SCH as 스케줄러
  participant RUN as runner
  participant G as 운동 그래프
  participant WX as Open-Meteo
  participant ME as 나 (승인함)
  participant CAL as 캘린더
  participant MSG as Discord

  SCH->>RUN: 08:30 thread workout:2026-12-24 시작
  RUN->>G: collect → extract → decide
  G->>WX: 19:00 예보 조회
  WX-->>G: 맑음
  G-->>RUN: ctx.request_approval(card)
  RUN->>RUN: interrupt, Checkpointer 저장 (WAITING_APPROVAL)
  ME->>RUN: 승인 (서버에서 검증하는 승인 자격증명)
  RUN->>RUN: 상태·중복 검사 후 같은 thread 재개 (EXECUTING)
  RUN->>CAL: find_by_key(run_id) 없음 → create_event
  CAL-->>RUN: event_id
  RUN->>MSG: post_card
  alt 카드 게시 성공
    MSG-->>RUN: message_id
    RUN->>CAL: verify(event_id)
    RUN->>MSG: verify(message_id)
    RUN->>RUN: SUCCEEDED, 결과 알림
  else 카드 게시 실패
    MSG--xRUN: error
    RUN->>CAL: undo: delete_event(event_id)
    alt 삭제 성공
      RUN->>CAL: verify → 없음 (COMPENSATED)
    else 삭제도 실패
      RUN->>RUN: MANUAL_REQUIRED, 남은 event_id와 복구 절차 기록
    end
  end
```

## 폴더 구조

운동 에이전트 코드는 `agents/workout/`과 `web/agents/workout/` 안에만 있고, 플랫폼에는 `AGENTS` 목록에 한 줄만 추가합니다. 어댑터는 팀 공용입니다.

```text
agents/workout/
├── __init__.py      # WorkoutAgent (플랫폼 계약 구현)
├── state.py         # WorkoutState, Profile, Session, Plan
├── schema.py        # LLM 출력 스키마
├── prompts.py       # 추출 프롬프트
├── rules.py         # decide, 부위·슬롯·날씨 규칙 (순수 함수)
├── graph.py         # build_graph(ctx)
├── cards.py         # 승인 카드, 루틴 카드, 알림 문구 템플릿
└── store.py         # Neon workout_* 테이블 읽기·쓰기
adapters/
├── weather/open_meteo.py
├── calendar/        # port.py, google.py (icloud.py는 나중에)
└── messenger/       # port.py, discord.py (kakao.py, telegram.py는 나중에)
scripts/seed_exercises.py   # wger → EXERCISE_CATALOG
web/agents/workout/
├── Model.jsx
└── Panel.jsx        # 기록 입력, 이번 주 현황, 몸무게, 설정
tests/agents/workout/
├── test_rules.py
├── test_weather_rules.py
├── test_schema.py
└── test_graph.py    # FakeContext로 승인·거절·스킵 분기
```

## 테스트 계획

규칙과 스키마는 플랫폼 없이 바로 시험하고, T1\~T8은 플랫폼이 준비되면 테스트 캘린더와 테스트 디스코드 채널로 돌립니다.

**단위 테스트 (플랫폼 없이)**

| 파일 | 케이스 |
| --- | --- |
| `test_rules.py` | 어제 운동 → none · 3일 공백 → gap · 목표 달성 + 3일 공백 → none · 일요일 2/3회 → behind · 기록 없음 → 설정일 기준 · 빠진 부위 선택 · 다 했으면 가장 오래된 부위 · 빈 시간 없음 → 없음 · 방해 금지 시간 제외 |
| `test_weather_rules.py` | 맑음 + 유산소 → 야외 러닝 · 비 + 유산소 → 런닝머신 · 비 + 하체 → 헬스장 · 폭설 → 홈트 · 한파 → 홈트 · 임계값 경계값 |
| `test_schema.py` | 사전에 없는 운동 ID → 실패 · 무게 600 → 실패 · 세트 0 → 실패 · 없는 log\_id → 실패 · 세트·횟수·분 모두 없음 → 실패 · 정상 기록 통과 |
| `test_graph.py` | FakeContext로 승인 → apply 호출 · 거절 → apply 없음 · none → 승인 요청 없음 · 빈 시간 없음 → 알림만 · 가볍게 → 분 절반 |

**시나리오 시험 T1\~T8**

| ID | 시험 | 기대 결과 | 실제 / 주입 |
| --- | --- | --- | --- |
| T1 | 3일 공백 → 승인 | 날씨 조회, 일정·카드 생성 후 재조회, SUCCEEDED | 실제 |
| T2 | 3일 공백 → 거절 (쉴래) | REJECTED, 외부 변경 없음, 거절 이유 기록 | 실제 |
| T3 | 무게 600 같은 잘못된 기록 / 깨진 LLM 출력 | 재시도 2회 후 FAILED, 쓰기 없음, 기록 needs\_review | 기록은 실제, LLM 오류는 주입 |
| T4 | 같은 날 스케줄 2번 | 기존 실행 반환, 일정·카드 중복 없음 | 실제 |
| T5 | 같은 승인 재전송 / 자격증명 없는 승인 | 둘 다 거부, 중복 실행 없음 | 실제 |
| T6 | 날씨 timeout / 캘린더 쓰기 timeout | 날씨는 2회 재시도 후 FAILED, 캘린더는 find\_by\_key로 확인 후 판단 | 오류 주입 |
| T7 | 일정 생성 후 카드 게시 실패 | 일정 삭제 후 재조회, COMPENSATED | 일정 생성·삭제는 실제, 카드 실패만 주입 |
| T8 | 일정 삭제도 실패 | MANUAL\_REQUIRED, 남은 event\_id와 복구 절차 기록 | 오류 주입 |

추가: 24시간 무응답 → EXPIRED, 주간 목표 달성 주 → 알림 0건, 폭설 예보 → 홈트 제안

## 구현 단계

개인화는 3단계로 나눕니다. **4일차에 T1\~T8이 끝나지 않았으면 3단계는 멈추고** 필수 기준부터 마칩니다.

| 단계 | 내용 | 목적 |
| --- | --- | --- |
| **1단계** | 기록 입력, wger 사전 seed, LLM 추출·검증, 판단 규칙, Open-Meteo 날씨 규칙, 승인 → 캘린더 + 디스코드 카드, 보상, 기록 시 간식 +1 | 발제 필수 충족 |
| **2단계** | 승인 버튼 "가볍게 / 쉴래 + 이유", 친밀도별 말투 템플릿, 몸무게 입력과 BMI 계산 | 개인화 맛보기 |
| **3단계** | 타이밍 학습 (요일×시간대별 승인·실제 운동 비율로 슬롯 점수), 실패 패턴 학습 (거절 이유가 몰리는 요일·시간 피하기), 주간·월간 어워즈 데이터, 냉장고 공유 뷰 | 실제로 쓰면서 쌓인 데이터로 완성 |

- 3단계 학습은 몇 주치 기록이 쌓여야 의미가 있습니다. 발제 기간에는 가상 이력으로 동작만 보여 주고, 진짜 효과는 프로젝트 후 실사용에서 확인합니다.
- 1단계부터 제안 시각, 승인 결정·이유, 실제 기록 시각을 남겨 3단계의 재료를 쌓습니다.

**1단계 작업 순서**

1. `rules.py` + 단위 테스트 (플랫폼 불필요)
2. `seed_exercises.py`로 wger 사전 준비, `schema.py` + `prompts.py` + `test_schema.py` (LLM은 스텁부터)
3. Open-Meteo 어댑터와 날씨 규칙
4. `state.py` + `graph.py` + `test_graph.py` (FakeContext)
5. 캘린더 읽기·쓰기, 디스코드 게시·삭제를 테스트 계정으로 실제 호출
6. 플랫폼 연결: 진짜 `ctx`, 승인함, 알림
7. `Panel.jsx`: 기록 입력, 이번 주 현황
8. T1\~T8 시나리오

## 미정 사항

**튜터님 확인**

- [ ] 디스코드 루틴 카드 게시를 "승인 후 외부 상태 변경"으로 인정하는지
- [ ] SKIPPED 상태를 써도 되는지

**팀 합의**

- [ ] `CalendarPort`, `MessengerPort`, 날씨 어댑터를 팀 공용(`adapters/`)으로 만들지, 담당은 누구인지
- [ ] 플랫폼 알림(승인 대기·결과)은 어느 메신저로 보내는지
- [ ] 냉장고 지킴이와 공유할 Neon 읽기 전용 뷰의 필드
- [ ] `architecture.md`, README의 할 일 앱(Todoist)·햄스터 표기를 이 문서에 맞게 고치는 시점
- [ ] 캐릭터·글로브 이름 확정

**내가 정할 것**

- [ ] 규칙 우선순위: 주간 목표를 채운 주에는 3일 공백이어도 조용히 있는 게 맞는지
- [ ] 날씨 임계값 (비 0.5mm/h, 폭설 1cm/h, 한파 −10°C)
- [ ] 날씨 조회 실패 시 FAILED로 끝낼지, 헬스장 기본값으로 계속할지
- [ ] 기록 하나가 검증에 실패하면 실행 전체를 멈출지, 그 기록만 빼고 진행할지
- [ ] 부위별 홈트 템플릿 내용
- [ ] wger 운동 데이터의 라이선스 표기 방법, Open-Meteo 출처 표기 위치
