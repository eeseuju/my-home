# 운동 에이전트 설계 블루프린트

Dec 22, 2026 · @myungji · Dec 23, 2026 팀 코드(`src/globee/core`) 기준으로 수정, 핏 글로비 노션 정리 반영

> 캐릭터 이름은 **핏 글로비**입니다. 캐릭터는 바뀔 수 있어서 이 문서는 주로 **운동 에이전트**로 부릅니다. 코드 이름은 `workout`입니다.
>
> 이 문서는 `src/globee/core`의 계약(`contract.py`), 상태(`states.py`), 실행기(`runner.py`)와 `adapters/google_calendar.py`에 맞춰 썼습니다. core에 아직 없는 기능은 **⏳ core 예정**으로 표시합니다.

## 개요

운동 에이전트는 헬스장에서 부위별 분할로 운동하는 사람이 **작심삼일로 끝나지 않게** 돕습니다. 우리 웹에 남긴 운동 기록을 매일 아침 확인하다가, 3일째 기록이 없거나 주간 목표에 뒤처질 때만 빈 시간에 운동을 제안합니다. 승인하면 캘린더 일정을 만들고, 헬스장에서 보면서 따라 할 **루틴 카드**를 메신저로 보냅니다.

| 항목 | 내용 |
| --- | --- |
| 에이전트 이름 | `workout` (운동 에이전트, 캐릭터: 핏 글로비) |
| 코드 위치 | `src/globee/agents/workout/` |
| 사용자 | 헬스장 부위별 분할(상체·하체·유산소·코어) 운동을 하는 1인 |
| 트리거 | 매일 06:30 KST 스케줄 (`schedule = "30 6 * * *"`, 내 기상 시간) |
| 기록 입력 | 우리 웹에서 직접 입력 → `accept`로 검증·저장 (부위 버튼 + 자유 텍스트) |
| LLM 역할 | 자유 텍스트 기록 → 운동·세트·횟수·무게 **구조화 추출** (스키마 검증) |
| 판단 | 규칙 코드 (3일 공백, 주간 목표, 빠진 부위, 날씨 → 유산소 형태) |
| 외부 도구 3종 | Open-Meteo 날씨 예보 (읽기), Google Calendar (쓰기), Discord 루틴 카드 (쓰기) |
| 승인 후 외부 변경 | 캘린더 운동 일정 생성, 디스코드 루틴 카드 게시 |
| 내부 저장소 | Neon (`DATABASE_URL`, `workout_*` 테이블). 외부 도구 수에 포함하지 않음 |

**목표**

- 잘하고 있을 때는 말을 걸지 않는다
- 승인 전에는 캘린더와 메신저에 아무것도 만들지 않는다
- 중간에 실패하면 만든 것을 되돌리고, 되돌리지 못하면 사람에게 넘긴다
- 기록할 동기는 잔소리가 아니라 친밀도·간식 보상으로 만든다

**범위 밖**

- 운동 강도·무게 **추천** (루틴 카드는 지난번 기록을 보여 줄 뿐 새 무게를 정하지 않음)
- 체성분 실데이터, 웨어러블·건강 앱 연동
- 다른 에이전트를 직접 호출하는 협업 (냉장고와는 Neon 읽기 전용 뷰와 wger 데이터로만 연결)
- 여러 사용자 (1인용)

## 한눈에 보기

```mermaid
flowchart LR
  subgraph WEB["우리 웹"]
    IN[운동 기록 입력<br/>부위 버튼 + 자유 텍스트]
    APR[승인함]
  end

  subgraph CORE["core (공통)"]
    SCH[스케줄러<br/>매일 06:30]
    RUN[Runner<br/>멈춤 · 재개]
    AUD[감사로그]
    NTF[Discord 알림]
  end

  subgraph AGENT["운동 에이전트"]
    G1[gather<br/>기록 · 일정 수집]
    G2[extract<br/>LLM 구조화 + 검증]
    G3[decide<br/>3일 공백 · 주간 미달]
    G4[plan<br/>부위 · 빈 시간 · 날씨]
    G5[approval<br/>승인 대기]
    G6[execute<br/>일정 → 루틴 카드]
  end

  DB[(Neon<br/>workout_* 테이블)]
  WX[Open-Meteo<br/>날씨 · 읽기]
  CAL[Google Calendar<br/>읽기 · 쓰기]
  DC[Discord<br/>루틴 카드 · 쓰기]
  WG[wger<br/>운동 사전]

  IN --> DB
  SCH --> RUN --> G1 --> G2 --> G3 --> G4 --> G5
  G5 -. 승인 카드 .-> APR
  APR -- 승인 --> RUN --> G6
  G1 --> DB & CAL
  G2 --> DB
  G4 --> WX
  G6 --> CAL & DC
  WG -. 운동 사전 seed .-> DB
  RUN --> AUD & NTF
```

| 도구 | 하는 일 | 읽기/쓰기 | 되돌리기 |
| --- | --- | --- | --- |
| Open-Meteo | 제안 시각 날씨로 장소 결정 (헬스장 · 러닝 · 홈트) | 읽기 | 없음 |
| Google Calendar | 빈 시간 찾기, 운동 일정 만들기 | 읽기 · 쓰기 | 일정 삭제 |
| Discord | 오늘의 루틴 카드 보내기 | 쓰기 | 메시지 삭제 |
| wger | 운동 사전(1단계), 몸무게(2단계), 영양 일기 읽기(V2) | 읽기 | 없음 |
| Neon | 기록 · 운동 사전 · 게시 기록 저장 (내부 저장소) | 읽기 · 쓰기 | 외부 도구 수에 포함 안 함 |

## 실제 사용 시나리오

> 등장: 명지(헬스장 부위별 분할 운동, 주 3회 목표), 핏 글로비, 냉장고 지킴이
>
> 시연은 테스트 캘린더 · 테스트 디스코드 채널 · 가상 기록으로 진행합니다. 괄호 안의 T1\~T8은 [테스트 계획](#테스트-계획)의 시나리오 시험 번호입니다.

### 🌱 일요일 밤: 처음 만나는 날

명지는 "이번엔 진짜 꾸준히 한다"고 다짐하며 우리 웹에서 나의 방 글로브를 연다. 책상 위의 핏 글로비를 눌러 설정을 마친다.

- 분할: 상체 / 하체 / 유산소 / 코어, 주간 목표 **3회**
- 운동하기 좋은 시간: 평일 18:00\~22:00, 주말 09:00\~13:00
- 위치: 사는 동네 (날씨 예보 좌표로만 사용)
- 키 165cm (BMI 계산용, 한 번만)
- 루틴 카드를 받을 디스코드 채널 연결

글로비가 날개를 파닥이며 인사한다. "내일부터 같이 해요!"

### 💪 월요일 저녁: 첫 기록

퇴근길에 헬스장에 들러 상체를 했다. 집에 와서 웹에서 **상체** 버튼을 누르고 대충 적는다.

```text
벤치 5x5 60, 랫풀 4x10 45, 덤벨숄더 3x12 12
```

저장하자마자 **간식 +1** 🍪. 간식을 주니 글로비 친밀도가 오른다.
기록은 원문 그대로 저장되고, 정리는 다음 날 아침 에이전트가 한다.

### 😮‍💨 화·수요일: 야근의 늪

이틀 연속 야근. 운동도 기록도 없다.
글로비는 매일 06:30에 깨어나 확인하지만, 아직 3일이 안 돼서 **조용히 다시 잔다.** 알림도 없다. (SKIPPED)

화요일 아침에는 월요일 기록을 LLM이 정리해 둔다.
"벤치" → Bench Press 5세트 × 5회 60kg. 운동 사전에 있는 운동인지, 숫자가 말이 되는지 검증까지 통과.

### ⏰ 목요일 06:30: 글로비가 말을 건다 (T1)

알람을 끄고 폰을 보니 디스코드 알림이 와 있다.

> 🏋️ 운동 제안이 있어요. 우리 웹에서 확인해 주세요.

마지막 운동(월)에서 3일째. 글로비가 하는 일:

1. 이번 주 안 한 부위 → **하체** 선택
2. 캘린더를 보니 오늘 19:00\~20:00이 비어 있음
3. 19시 날씨 확인 → 맑음, 하체는 실내라 상관없음

웹 승인함에 카드가 올라와 있다.

```text
🏋️ 3일째 기록이 없어요 · 이번 주 1/3회
오늘 19:00 하체 60분, 어때요?
이번 주 빠진 부위: 하체 · 유산소 · 코어
날씨: 19시 맑음 · 실내 운동

만들 것
- 캘린더: 19:00~20:00 "하체 60분"
- 디스코드: 오늘의 루틴 카드

[넣어 줘]  [가볍게 (30분)]  [오늘은 쉴래 ▾ 피곤 / 바쁨 / 아픔]
```

명지는 양치하면서 **넣어 줘**를 누른다.

- 캘린더에 "하체 60분" 일정이 생기고
- 디스코드에 루틴 카드가 온다

```text
🏋️ 오늘의 루틴 · 하체 · 19:00 (60분)
지난번 하체 (12/15)
- 스쿼트 5×5 70kg
- 레그프레스 4×12 120kg
- 루마니안 데드리프트 3×10 50kg
날씨: 운동 시간 맑음 · 실내 운동이라 영향 없음
```

저녁 7시, 헬스장에서 폰으로 이 카드를 보며 그대로 따라 한다. 집에 와서 기록하고 간식 +1 🍪.

> (V2) 오후에 냉장고 지킴이가 "오늘 하체"를 보고 냉장고 속 닭가슴살로 고단백 저녁을 제안한다.

### 😴 (만약) 목요일에 너무 피곤했다면 (T2)

카드를 받았지만 몸이 천근만근. **오늘은 쉴래 → 피곤**을 누른다.

- 캘린더와 디스코드에는 아무것도 생기지 않는다. (REJECTED)
- "목요일, 피곤"이라는 이유가 남는다. 나중에 "목요일은 자주 피곤하네" 패턴을 찾는 재료가 된다.
- 글로비는 오늘 더 묻지 않고, 내일 아침 다시 판단한다.

### 🌧️ 일요일 06:30: 비 오는 날의 유산소

이번 주 2/3회. 남은 1회 ≥ 남은 요일 1일이라 **주간 미달**로 깨어난다.
이번 주 안 한 **유산소**를 10:00에 넣으려는데, 10시 예보가 **비**.
→ 야외 러닝 대신 **헬스장 런닝머신 30분**을 제안한다.

> 폭설이나 한파 예보였다면? 헬스장 대신 **홈트**(맨몸 운동 템플릿)를 제안한다.

승인하고 런닝머신을 뛰고 오니, 주간 목표 3/3 달성 🎉 글로비가 한 단계 진화한다.

### 🌟 다음 주: 잘하고 있는 주

월·수·금 꾸준히 기록. 글로비는 일주일 내내 **한 번도 말을 걸지 않는다.**
잘하고 있을 때는 조용히 지켜보는 게 글로비의 일이다. 대신 간식과 친밀도가 쌓인다.

### ⚠️ 문제가 생긴 날들

**잘못 적은 기록 (T3)**
"벤치 5x5 600"이라고 적었다. 다음 날 아침 LLM이 정리하려는데 600kg은 검증 범위(0\~500kg)를 넘는다. 두 번 다시 시도해도 실패.

- 그날 실행은 아무것도 만들지 않고 끝난다. (FAILED)
- 웹의 그 기록에 "확인이 필요해요"가 뜬다. 60으로 고치면 다음 날 다시 읽는다.

**같은 날 두 번 실행 (T4)**
서버를 다시 켜는 바람에 06:30 실행이 두 번 돌았다.

- 같은 날짜의 실행이 이미 있어서 새로 만들지 않는다. 일정도 카드도 하나뿐.

**승인 버튼을 두 번 누름 (T5)**
인터넷이 느려서 넣어 줘를 두 번 눌렀다.

- 두 번째는 "이미 결정됨"으로 무시된다. 일정이 두 개 생기지 않는다.

**날씨 서버가 응답이 없음 (T6)**
날씨 예보를 세 번 물어봐도 대답이 없다.

- 장소를 정할 수 없으니 제안하지 않고 끝난다. 아무것도 만들지 않는다. (FAILED)

**일정은 만들었는데 카드가 실패 (T7)**
캘린더 일정은 생겼는데 디스코드가 멈춰서 카드가 안 갔다.

- 글로비가 만든 일정을 지우고, 정말 지워졌는지 다시 확인한다. (COMPENSATED, ⏳ core 보상 기능이 생긴 뒤. 지금은 MANUAL\_REQUIRED)
- 디스코드 알림: "🏋️ 루틴 카드를 못 보내서 일정도 지웠어요. 바뀐 건 없어요."

**지우는 것까지 실패 (T8)**
일정을 지우려는데 캘린더도 응답이 없다.

- 사람에게 넘긴다. (MANUAL\_REQUIRED)
- 알림: "🏋️ 일정을 지우지 못했어요. 캘린더에서 "하체 60분" 일정을 직접 확인해 주세요."
- 감사로그에 남은 일정 ID와 복구 방법이 기록된다. 심연 요정 화면에서 확인할 수 있다.

### 📅 한 달 뒤: 월간 어워즈 (V2)

- 이번 달 운동 13회, 제일 많이 한 부위: 상체, 제일 빠뜨린 부위: 코어
- 몸무게·BMI 변화 그래프 (몸무게는 wger에 기록한 값, BMI는 코드로 계산)
- 운동한 날 저녁 식단 (냉장고 지킴이가 기록한 영양 일기)

명지는 처음으로 작심삼일이 아닌 한 달을 보냈다. 글로비는 왕관을 썼다. 👑

## core와의 경계

운동 에이전트는 `Agent` 계약(`src/globee/core/contract.py`)을 구현해 **무엇을 받고, 무엇을 판단하고, 무엇을 만들지**만 정합니다. 실행 생성, 멈춤·재개, 승인 저장, Action 실행, 상태 전이와 감사로그는 core가 맡습니다. 에이전트 코드는 어댑터를 직접 호출해 쓰지 않고(`ctx.execute`로만), 다른 에이전트를 import하지 않습니다.

```mermaid
flowchart LR
  subgraph Agent["src/globee/agents/workout (내가 만드는 것)"]
    ACC[accept<br/>기록 검증·저장]
    COL[collect · business_key<br/>오늘 처리할 대상 1건]
    GRAPH[build_graph<br/>읽기·판단·계획]
    CARD[approval_card<br/>뭐라고 물을지]
    ACT[actions<br/>무엇을 바꾸고 어떻게 되돌릴지]
  end
  subgraph Core["src/globee/core (공통)"]
    RUN[Runner<br/>실행 생성·멈춤·재개]
    APR[approvals<br/>결정·choice·reason 저장]
    EXE[_execute<br/>Step 실행·find_existing·verify]
    AUD[audit<br/>상태 전이 기록]
    OUT[outbox · 보상<br/>⏳ core 예정]
  end
  subgraph Adapters["src/globee/adapters"]
    WEA[open_meteo.py<br/>새로 만듦]
    CAL[google_calendar.py<br/>있음 · 일정 목록 읽기 추가]
    MSG[discord.py<br/>새로 만듦]
  end
  DB[(Neon<br/>workout_* 테이블)]
  RUN --> COL
  RUN --> GRAPH
  GRAPH -- ctx.request_approval --> APR
  GRAPH -- "ctx.execute(Steps)" --> EXE
  CARD --> APR
  ACT --> EXE
  ACC --> DB
  GRAPH --> DB & CAL & WEA
  EXE --> CAL & MSG
  RUN --> AUD
```

| 내가 만드는 것 (`WorkoutAgent`) | core가 주는 것 |
| --- | --- |
| `accept`: 기록 입력 검증·저장, 잘못되면 `InvalidInput` | `Runner.submit`: 웹 입력을 `accept`로 넘김 |
| `config_model`: 분할, 주간 목표, 시간대, 위치 | 설치마다 `agent_installations.config`(jsonb)에 저장, `ctx.config`로 검증된 값 전달 |
| `collect` · `business_key`: 오늘 날짜 1건 | 스케줄 실행, `runs`의 unique 키로 같은 날 중복 실행 방지 |
| `build_graph`: 읽기·추출·판단·계획·승인 요청·실행 노드 | Checkpointer로 멈춤과 같은 실행 재개 |
| `approval_card`: 승인 카드 (`choices` 포함) | 승인·거절 저장 (`choice`, `reason`), 24시간 만료 판정 |
| `actions`: 일정 생성·삭제, 카드 게시·삭제 | `_execute`: Step 순서 실행, `find_existing` → `do`, 외부 ID 저장, `verify` |
| 루틴 카드·승인 카드 문구 | 상태 전이와 감사로그 (`set_status`) |
| | ⏳ 보상(역순 undo), `ctx.notify`(outbox 알림), 노드별 감사로그 |

**알림과 루틴 카드는 다릅니다.** `.env.example`의 `DISCORD_WEBHOOK_WORKOUT`은 "Discord 알림" 묶음에 있지만, 루틴 카드는 알림이 아니라 **승인 후 쓰기(Action)**로 만듭니다. 역할이 달라서 **디스코드 채널과 웹훅을 나눕니다** (예: `#운동-알림`은 core 알림, `#오늘의-루틴`은 루틴 카드).

| | core 알림 (outbox, ⏳ 예정) | 운동 에이전트의 루틴 카드 (Action) |
| --- | --- | --- |
| 언제 | 승인 대기, 결과 통지 | **승인 후** `ctx.execute` 안에서 |
| 내용 | "확인해 주세요", "완료됐어요" | 오늘의 루틴 (업무 결과물) |
| 실패하면 | 재시도, 감사로그 | 외부 ID 저장, 보상 대상 (삭제) |
| 외부 도구 증빙 | 아님 | 해당 |

## 기록 입력 (`accept`)

우리 웹에서 기록을 저장하면 core의 `Runner.submit`이 `WorkoutAgent.accept`를 부릅니다. `run_on_accept = False`라서 기록할 때마다 실행하지 않고, 다음 06:30 실행에서 모아 처리합니다.

| payload 필드 | 검증 | 잘못되면 |
| --- | --- | --- |
| `category` | 설정한 분할 목록 중 하나 | `InvalidInput` |
| `text` | 공백 제외 1\~200자 | `InvalidInput` |
| `done_on` | 날짜, 오늘 이후 불가, 14일 이전 불가 | `InvalidInput` |

- 통과하면 `workout_logs`에 `parse_status = pending`으로 저장하고 기록 ID를 돌려줍니다.
- `InvalidInput` 메시지에는 사용자가 쓴 글을 넣지 않습니다 (`errors.py` 규칙).
- 간식 +1은 저장 성공 후 웹(플랫폼) 쪽에서 줍니다.

## 전체 흐름

core가 `collect`로 오늘 날짜 1건을 받아 실행을 만들고, 그래프를 돌립니다. 말을 걸 이유가 없으면 승인 요청 없이 끝나고(SKIPPED), 이유가 있을 때만 멈춰서 승인을 기다립니다.

```mermaid
flowchart TD
  T([06:30 스케줄 → collect: 오늘 날짜]) --> G[gather<br/>Neon 기록 · 캘린더 일정]
  G -->|읽기 실패| F1([FAILED · 쓰기 없음])
  G --> E[extract<br/>새 기록을 LLM으로 구조화]
  E -->|검증 실패, 재시도 2회 후| F2([FAILED · 쓰기 없음 · 기록에 확인 필요 표시])
  E --> D{decide<br/>목표 달성? 3일 공백? 주간 미달?}
  D -->|말 걸 이유 없음| S1([SKIPPED])
  D -->|제안 필요| P[plan<br/>부위 · 빈 시간 · 날씨 예보]
  P -->|빈 시간 없음| S2([SKIPPED])
  P -->|날씨 읽기 실패| F3([FAILED · 쓰기 없음])
  P --> A[[approval · interrupt]]
  A -->|쉴래 + 이유| R([REJECTED · 변경 없음])
  A -->|24시간 지나 결정| X([EXPIRED · 변경 없음])
  A -->|넣어 줘 / 가볍게| EX[execute<br/>Step: 일정 → 카드]
  EX -->|성공 + verify| OK([SUCCEEDED])
  EX -->|아무것도 못 만들고 거절됨| F4([FAILED])
  EX -->|일부 만든 뒤 실패| M([지금: MANUAL_REQUIRED<br/>⏳ 보상 후: COMPENSATED / MANUAL_REQUIRED])
```

1. **collect** (그래프 밖, core가 부름): 오늘 처리할 대상 `{"run_date": 오늘}` 1건을 돌려줍니다. `business_key`는 날짜입니다.
2. **gather**: 지난 14일 기록, 오늘·내일 캘린더 일정을 읽습니다. 설정은 `ctx.config`에서 읽습니다.
3. **extract**: 아직 구조화하지 않은 기록 원문을 LLM이 운동 목록으로 바꾸고, 스키마와 wger 운동 사전으로 검증합니다.
4. **decide**: 규칙으로 말을 걸지 정합니다.
5. **plan**: 부위를 고르고, 빈 시간을 찾고, 그 시각의 날씨 예보로 장소·형태를 정합니다.
6. **approval**: `ctx.request_approval(card)`로 멈춥니다. 재개되면 이 노드가 처음부터 다시 돌기 때문에 **여기서는 외부를 읽거나 쓰지 않습니다.**
7. **execute**: 승인된 `choice`로 Step을 만들어 `ctx.execute`에 넘깁니다.

결과 알림은 core의 `ctx.notify`가 생기면 붙입니다 (⏳ core 예정).

## 그래프 노드 상세

외부를 바꾸는 노드는 `execute` 하나뿐입니다. 그 앞의 노드는 읽기만 해서 실패해도 되돌릴 것이 없습니다. 그래프 안에서 난 예외는 core가 잡아 상태를 정합니다 (승인 전 → FAILED).

| 노드 | 하는 일 | 읽는 State | 쓰는 State | 외부 호출 | 실패하면 |
| --- | --- | --- | --- | --- | --- |
| `gather` | 기록·캘린더 일정 수집 | `item` | `raw_logs`, `sessions`, `events` | Neon 읽기, 캘린더 일정 목록 읽기 | `LookupUnavailable` 등 → FAILED |
| `extract` | 새 기록 원문 → 운동 목록 | `raw_logs` | `sessions`, `parse_errors` | LLM (재시도 포함 최대 3회) | 검증 실패 2회 재시도 → 예외 → FAILED |
| `decide` | 목표 달성·3일 공백·주간 미달 판단 | `sessions`, `item` | `nudge`, `last_done` | 없음 | 순수 함수라 외부 실패 없음 |
| `plan` | 부위·슬롯·날씨 형태 결정 | `nudge`, `sessions`, `events` | `plan` | Open-Meteo 읽기 | 빈 시간 없음 → 그래프 종료(SKIPPED) / 날씨 실패 → FAILED |
| `approval` | `ctx.request_approval(card)`로 멈춤 | `plan` | `choice` | 없음 | 거절 → REJECTED, 24시간 → EXPIRED (core가 처리) |
| `execute` | `ctx.execute([Step("calendar.create_event", …), Step("messenger.post_card", …)])` | `plan`, `choice` | 없음 (외부 ID는 core가 `runs.external_ids`에 저장) | 캘린더 쓰기, 디스코드 쓰기 | 지금: FAILED / MANUAL\_REQUIRED, ⏳ 보상 후: COMPENSATED |

## 상태 모델과 상태 전이

그래프 State는 에이전트가 `TypedDict`로 정의합니다. 실행 상태, 외부 ID, 오류는 core가 `runs` 테이블에 저장하므로 State에 넣지 않습니다. thread\_id는 core가 `workout:{run_id}`로 정하고, 하루 한 번은 `business_key`(날짜)와 `runs`의 unique 키가 막습니다.

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `item` | dict | `collect`가 돌려준 대상 `{"run_date": "2026-12-24"}` |
| `raw_logs` | 기록 원문 목록 | 아직 구조화하지 않은 기록 (`parse_status = pending`) |
| `sessions` | Session 목록 | 구조화된 지난 14일 운동 |
| `parse_errors` | 오류 목록 | 검증 실패 내용 (T3 증빙, 원문은 넣지 않음) |
| `events` | 일정 목록 | 오늘·내일 캘린더 일정 (빈 시간 계산용) |
| `last_done` | 날짜 또는 없음 | 마지막 운동일 |
| `nudge` | `none` / `gap` / `behind` | 판단 결과 |
| `plan` | Plan 또는 없음 | 제안할 부위·시각·분·장소·날씨 요약 |
| `choice` | `"넣어 줘"` / `"가볍게"` | 승인할 때 고른 값 (`ctx.request_approval`의 반환값) |

설정(분할, 주간 목표, 시간대, 위치)은 State가 아니라 `ctx.config`(`WorkoutConfig`)에서 읽습니다.

core의 실제 전이(`states.py`)에 맞춘 그림입니다. core는 실행을 만들자마자 VALIDATED로 바꾸고, 그래프가 멈추면 PLANNED → WAITING\_APPROVAL, 멈추지 않고 끝나면 SKIPPED로 바꿉니다.

```mermaid
stateDiagram-v2
  [*] --> RECEIVED: collect가 오늘 날짜 반환
  RECEIVED --> VALIDATED: 실행 생성 (core)
  VALIDATED --> FAILED: 그래프 안 예외 (읽기·검증·날씨 실패)
  VALIDATED --> SKIPPED: 승인 요청 없이 종료 (말 걸 이유 없음 / 빈 시간 없음)
  VALIDATED --> PLANNED: 승인 요청으로 멈춤
  PLANNED --> WAITING_APPROVAL: 승인함 열림
  WAITING_APPROVAL --> REJECTED: 쉴래
  WAITING_APPROVAL --> EXPIRED: 24시간 지나 결정
  WAITING_APPROVAL --> EXECUTING: 넣어 줘 / 가볍게 (같은 thread 재개)
  EXECUTING --> SUCCEEDED: 일정 + 카드 생성, verify 통과
  EXECUTING --> FAILED: 만든 것 없이 거절됨
  EXECUTING --> MANUAL_REQUIRED: 일부 만든 뒤 실패 (지금)
  EXECUTING --> COMPENSATING: 일부 만든 뒤 실패 (⏳ 보상 후)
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

- "가볍게"는 승인할 때 고른 `choice`입니다. `execute` 노드가 분을 절반으로 줄인 Step을 만듭니다.
- EXPIRED는 지금 "24시간이 지난 뒤 누군가 결정하려 할 때" 저장됩니다. 시간이 지나면 저절로 바뀌는 기능은 ⏳ core 예정입니다.

## 설정 (`config_model`)

설치마다 `agent_installations.config`(jsonb)에 저장되고, core가 `WorkoutConfig`로 검증해 `ctx.config`로 넘깁니다. 키나 토큰, 건강 정보는 넣지 않습니다.

| 필드 | 기본값 | 검증 |
| --- | --- | --- |
| `split` | `["상체", "하체", "유산소", "코어"]` | 1\~6개, 중복 없음 |
| `weekly_goal` | 3 | 1\~7 |
| `weekday_window` | 18:00\~22:00 | 시작 < 끝 |
| `weekend_window` | 09:00\~13:00 | 시작 < 끝 |
| `lat`, `lon` | 없음 (설정 필수) | 한국 범위 좌표 |
| `rain_mm_per_h` | 0.5 | 0 초과 |
| `snow_cm_per_h` | 1.0 | 0 초과 |
| `cold_celsius` | −10 | −30\~0 |

## 데이터 모델 (Neon)

진실은 Neon 하나입니다. 판단은 모두 Neon에서 읽고, 외부 도구에 적은 내용을 다시 판단에 쓰지 않습니다. 테이블은 `src/globee/agents/workout/sql/001_workout.sql`에 두면 core의 `migrate`가 core 테이블 다음에 적용합니다. 한 번 적용한 SQL 파일은 고치지 않고 `002_...sql`로 추가합니다.

```mermaid
erDiagram
  AGENT_INSTALLATIONS ||--o{ WORKOUT_LOGS : "설치별"
  WORKOUT_LOGS ||--o{ WORKOUT_SESSION_ITEMS : "구조화"
  WORKOUT_EXERCISES ||--o{ WORKOUT_SESSION_ITEMS : "검증 기준"
  AGENT_INSTALLATIONS ||--o{ WORKOUT_BODY_METRICS : "설치별"
  WORKOUT_LOGS {
    uuid id PK
    uuid installation_id FK
    string category "사용자가 누른 부위 버튼"
    string raw_text "벤치 5x5 60"
    date done_on
    string parse_status "pending, ok, needs_review"
  }
  WORKOUT_SESSION_ITEMS {
    uuid log_id FK
    int exercise_id FK "wger ID"
    int sets "1-20"
    int reps "1-100"
    float weight_kg "0-500"
    int minutes "1-600"
  }
  WORKOUT_EXERCISES {
    int exercise_id PK "wger ID"
    string name_en
    string aliases_ko "벤치, 벤치프레스"
    string category "상체, 하체, 유산소, 코어"
  }
  WORKOUT_BODY_METRICS {
    uuid installation_id FK
    date measured_on
    float weight_kg
    int height_cm
    float bmi "코드로 계산"
  }
```

- `WORKOUT_EXERCISES`는 wger의 운동·근육 목록을 미리 받아 저장(seed)하고, 한국어 줄임말 별칭을 붙입니다. 실행 중에 wger를 부르지 않으므로 외부 도구 수에 넣지 않습니다.
- 승인 결정·`choice`·거절 이유는 core의 `approvals` 테이블에 남습니다. V2 학습은 이 기록과 실제 운동 기록을 함께 읽습니다.
- 키는 설정이 아니라 `WORKOUT_BODY_METRICS`에 둡니다. 건강 정보를 설정 jsonb에 섞지 않기 위해서입니다.
- 냉장고 지킴이에게는 읽기 전용 뷰(오늘 운동 부위, 몸무게 추세)만 공개합니다. 필드는 냉장고 담당과 합의합니다.

## LLM 추출과 검증

LLM은 "이 기록에 어떤 운동을 몇 세트, 몇 회, 몇 kg 했는지"만 답합니다. 부위는 사용자가 누른 버튼이 기준이고, LLM은 정하지 않습니다. 모델은 `.env`의 `LLM_MODEL`을 씁니다.

**입력:** 기록 원문, 기록 ID, 사용자가 고른 부위, 그 부위의 사전 항목(ID, 영어 이름, 한국어 별칭)

**출력 스키마**

| 필드 | 규칙 |
| --- | --- |
| `log_id` | 입력에 있던 기록 ID만 허용 |
| `items[].exercise_id` | `WORKOUT_EXERCISES`에 있는 wger ID만 허용. 없는 운동을 만들어 내면 실패 |
| `items[].sets` | 1\~20 또는 없음 |
| `items[].reps` | 1\~100 또는 없음 |
| `items[].weight_kg` | 0\~500 또는 없음 |
| `items[].minutes` | 1\~600 또는 없음 (유산소) |
| 항목마다 | `sets`·`reps`·`minutes` 중 하나는 있어야 함 |

**실패 처리**

- 실패하면 오류 내용을 붙여 2회 재시도하고, 그래도 실패하면 예외를 던져 실행을 FAILED로 끝냅니다. 쓰기는 하지 않습니다 (T3).
- 실패한 기록은 `needs_review`로 표시해 우리 웹에서 고칠 수 있게 합니다.
- 발제 기간에는 가상 기록만 씁니다. 몸무게·BMI는 LLM에 보내지 않습니다.

## 판단 규칙

판단은 모두 `rules.py`의 순수 함수이고 LLM을 부르지 않습니다. 같은 입력과 날짜를 주면 같은 답이 나오므로 pytest로 끝까지 시험할 수 있습니다.

**말을 걸지 (decide)** · 위에서부터 먼저 맞는 규칙이 이깁니다.

| 순서 | 규칙 | 기준 | 결과 |
| --- | --- | --- | --- |
| 1 | 주간 목표 달성 | 이번 주(월요일 시작) 운동한 날 수 ≥ 주간 목표 | `none` |
| 2 | 3일 공백 | 오늘 − 마지막 운동일 ≥ 3일 | `gap` |
| 3 | 주간 미달 | 남은 횟수 ≥ 남은 요일 수 (오늘 포함) | `behind` |
| 4 | 그 외 | | `none` |
| - | 처음 쓰는 사람 | 기록이 하나도 없음 | 설치한 날을 마지막 운동일로 봄 |
| - | 하루 한 번 | 같은 날짜의 실행이 이미 있음 | 새 실행 없음 (core가 막음, T4) |

**무엇을, 언제, 어디서 (plan)**

| 단계 | 규칙 |
| --- | --- |
| 부위 | 이번 주에 아직 안 한 부위 중 분할 목록 순서대로. 다 했으면 가장 오래 안 한 부위 |
| 시간 | 오늘 남은 선호 시간대 → 내일 순서로, 기존 일정과 30분 띄운 빈 칸. 운동 제안 제외 시간(23:00\~06:30, 기상 전) 제외 |
| 길이 | 근력 60분, 유산소 30분. "가볍게"는 절반 |
| 날씨 | 그 시각의 시간별 예보로 장소·형태 결정 (아래 표) |

**날씨 → 장소·형태** (임계값은 `ctx.config`에서 읽음)

| 예보 (제안 시각) | 근력 (상체·하체·코어) | 유산소 |
| --- | --- | --- |
| 맑음·흐림 | 헬스장 | 야외 러닝 |
| 비 (강수 ≥ `rain_mm_per_h`) | 헬스장 | 헬스장 런닝머신 |
| 폭설 (적설 ≥ `snow_cm_per_h`) 또는 한파 (기온 ≤ `cold_celsius`) | **홈트** (부위별 맨몸 템플릿) | **홈트** |

모든 날짜·시각은 KST(Asia/Seoul)로 계산합니다.

## 외부 도구와 Action

서로 다른 외부 서비스 3종이고, 그중 2종(캘린더, 디스코드)이 승인 후 외부 상태를 바꿉니다. 쓰기는 core의 `_execute`가 Step 순서대로 `find_existing(표식)` → 없으면 `do(입력, 표식)` → 외부 ID 저장 → 전부 끝나면 `verify` 순으로 돌립니다. 표식은 core가 `run_id`(같은 Action을 여러 번 하면 `run_id:item`)로 만듭니다.

| 도구 | 업무상 역할 | 읽기 | 쓰기 (승인 후) | 되돌리기 | 인증 (`.env`) |
| --- | --- | --- | --- | --- | --- |
| Open-Meteo | 제안 시각의 예보로 유산소 형태·홈트 결정 | 시간별 기온·강수·적설 | 없음 | 없음 | 없음 (CC BY 4.0 출처 표기) |
| Google Calendar | 빈 시간 찾기, 운동 일정 | 오늘·내일 일정 목록 | 운동 일정 1건 | 일정 삭제 | `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_CALENDAR_ID` |
| Discord | 헬스장에서 볼 루틴 카드 | 없음 | 루틴 카드 1건 | 메시지 삭제 | `DISCORD_WEBHOOK_WORKOUT` |

**오류 분류** (`errors.py`의 네 가지로 바꿔서 던짐)

| 도구 | timeout | `RetryableError` / 재시도 | `RejectedError` | `ResultUnknownError` | `LookupUnavailable` |
| --- | --- | --- | --- | --- | --- |
| Open-Meteo | 5초 | 응답 없음·5xx·429 → 처음 1번 + 2번 | 4xx (좌표 오류 등) | 해당 없음 (읽기) | 3번 모두 실패 |
| Google Calendar (있음) | 읽기 10초, 쓰기 15초 | 응답 없음·5xx·429는 "결과 모름"으로 보고 조회 | 409 외 4xx | 쓰기 후 조회도 안 됨 | 조회 3번 모두 실패 |
| Discord | 10초 | 응답 없음·5xx·429는 "결과 모름" | 4xx | 게시 결과 불명확 | 보낸 흔적은 있는데 메시지 ID를 모름 |

**Action 목록** (Step 순서)

| Action (`Step.action`) | 입력 (`Step.input`) | do | undo | verify | find\_existing |
| --- | --- | --- | --- | --- | --- |
| `calendar.create_event` | `title`, `start`, `end`, `description` | 일정 생성. 일정 ID = 표식의 해시라 두 번 보내도 하나만 생김 | 일정 삭제 | 일정 조회 (취소된 일정은 없음으로 봄) | 표식 해시 ID로 조회 |
| `messenger.post_card` | 루틴 카드 본문 | 카드 게시 → 메시지 ID | 메시지 삭제 | 메시지 조회 | 아래 "디스코드 중복 방지" |

- 기존 `GoogleCalendar.create_event_action()`을 그대로 씁니다. 빈 시간 찾기용 **일정 목록 읽기**(`list(start, end)`)만 어댑터에 추가합니다.
- 순서는 캘린더 → 디스코드입니다. 일정이 핵심이고, 카드는 일정을 바탕으로 만드는 결과물이라 뒤에 둡니다.

**디스코드 중복 방지 (`find_existing`)**

core는 쓰기 전에 **항상** `find_existing(표식)`을 먼저 부릅니다. 그런데 디스코드 웹훅은 보낸 메시지를 검색할 수 없습니다. 그래서 게시 기록을 Neon에 먼저 남깁니다.

1. `do`: 보내기 **전에** `workout_card_posts`에 (표식, 상태=sending)을 저장 → 게시 → 메시지 ID를 받으면 (상태=sent, 메시지 ID) 저장
2. `find_existing`: 표식 기록이 없으면 `None` → 새로 게시 / `sent`면 메시지 ID 반환 / `sending`인데 ID가 없으면 `LookupUnavailable` → 사람이 확인 (MANUAL\_REQUIRED)
3. 한계: "보냈는데 응답을 못 받은" 경우는 자동으로 판단하지 않고 사람에게 넘깁니다. 디스코드 봇 토큰으로 채널 메시지를 읽으면 자동 확인이 가능하지만, 권한이 더 커져서 기본안에서는 쓰지 않습니다.

**교체 가능한 어댑터**

- 캘린더: 기존 `GoogleCalendar`의 메서드(`get`, `create`, `delete`, `find`, 추가할 `list`)를 캘린더 공통 모양으로 삼습니다. iPhone(CalDAV) 어댑터를 만들면 같은 메서드 이름을 구현합니다. 표식을 일정 ID로 쓸 수 없는 서비스는 설명 칸이나 커스텀 속성에 숨깁니다.
- 메신저: `post`, `delete`, `get`, 그리고 **삭제 가능 여부**를 공통 모양으로 합니다. Discord·Telegram은 삭제 가능, KakaoTalk 나에게 보내기는 삭제 불가라 정정 메시지로 보상합니다.
- 발제 기간에는 Google Calendar와 Discord만 구현하고, 다른 어댑터는 "추가하면 됨"으로 문서에 남깁니다.

## 승인 카드와 문구

승인은 우리 웹 승인함에서만 합니다. 몸무게·BMI는 어떤 문구에도 넣지 않습니다.

**승인 카드** (`ApprovalCard`)

| 필드 | 내용 |
| --- | --- |
| `title` | 이번 주 N/목표회 · 마지막 운동 N일 전 |
| `summary` | "3일째 기록이 없어요" 또는 "목표까지 N번 남았어요", 이번 주 빠진 부위, 제안 시각 날씨와 장소 (예: 비 → 런닝머신) |
| `planned` | 캘린더 "하체 60분" 19:00\~20:00, 디스코드 루틴 카드 |
| `approve_label` | 넣어 줘 |
| `reject_label` | 오늘은 쉴래 |
| `choices` | `["넣어 줘", "가볍게"]` → 승인할 때 고른 값이 `choice`로 돌아옴 |

- 거절 이유(피곤·바쁨·아픔)는 승인함 화면이 고르게 하고, core의 `decide(reason=...)`로 `approvals.reason`에 저장합니다. V2 학습에서 쓰려면 화면에서 정해진 값만 보내도록 합니다.

**알림 문구** (⏳ core의 `ctx.notify`가 생기면 사용)

| 때 | 문구 |
| --- | --- |
| 승인 대기 | 🏋️ 운동 제안이 있어요. 우리 웹에서 확인해 주세요. |
| 성공 | 🏋️ 오늘 19:00 하체 60분 넣었어요. 루틴 카드도 보냈어요! |
| 빈 시간 없음 | 🏋️ 이번엔 빈 시간이 없어서 제안을 쉬어요. |
| 되돌림 (COMPENSATED) | 🏋️ 루틴 카드를 못 보내서 일정도 지웠어요. 바뀐 건 없어요. |
| 수동 확인 (MANUAL\_REQUIRED) | 🏋️ 일정을 지우지 못했어요. 캘린더에서 "하체 60분" 일정을 직접 확인해 주세요. |
| 거절·만료·순항 | 보내지 않음 (감사로그만) |

**말투 (2단계):** 플랫폼의 글로비 친밀도 값을 읽어 문구 템플릿 3벌 중 하나를 고릅니다. 낮으면 조심스럽게, 높으면 친근하게 말합니다. 문구는 템플릿이고 LLM으로 만들지 않습니다.

## 글로비 친밀도

친밀도는 운동 에이전트가 아니라 **플랫폼(웹) 기능**입니다 (WBS: 친밀도·미니퀘스트·어워즈). 운동 에이전트는 운동 기록만 남기고, 웹이 화면을 열 때 Neon의 마지막 운동일로 계산합니다. 매일 줄이는 작업을 따로 돌리지 않습니다.

| 상황 | 친밀도 | 글로비 모습 |
| --- | --- | --- |
| 운동 기록 저장 | 간식 +1 (간식을 주면 +10) | 기뻐하며 날아다님 |
| 3일 공백 뒤 첫 기록 (컴백) | 간식 +2 | "돌아왔다!" 반짝 |
| 주간 목표 달성 | +20 | 진화 게이지 상승 |
| 1\~2일 쉼 | 변화 없음 | 평소대로 |
| 3일째 공백부터 | 하루 −5 | 시무룩, 날개 처짐 |
| 7일 이상 공백 | 하루 −10 | 구석에 앉아 졸음 |
| "오늘은 쉴래 → 아픔" | 그날은 안 떨어짐 | 걱정하는 표정 |
| 이번 주 목표를 이미 채움 | 안 떨어짐 | 평소대로 |

- 친밀도는 0 아래로 내려가지 않습니다.
- **진화 단계는 내려가지 않습니다.** 친밀도가 떨어져도 표정과 움직임만 바뀌고, 다시 운동하면 바로 풀립니다.
- 3일 공백 기준이 판단 규칙과 같아서, **06:30 제안 카드가 오는 날 = 글로비가 시무룩해지기 시작하는 날**입니다.
- 계산식: 친밀도 = 저장된 값 − (마지막 운동 후 3일째부터 하루 5, 7일째부터 하루 10). 플랫폼이 마지막 운동일을 읽을 수 있게 Neon 읽기 전용 뷰로 공개합니다.

## 냉장고 지킴이와 연결 (V2)

두 에이전트는 서로 부르지 않고, Neon 읽기 전용 뷰와 wger 데이터로만 이어집니다. 발제 기간에는 1단계(운동 사전)만 하고, 나머지는 냉장고 담당과 합의한 뒤 진행합니다.

```mermaid
flowchart TB
  subgraph W["운동 에이전트"]
    W1[06:30 운동 제안 → 승인]
    W2[다음 날 아침<br/>식단 · 몸무게 읽기]
  end
  subgraph F["냉장고 지킴이"]
    F1[저녁 레시피 제안<br/>운동한 날 → 고단백]
    F2[먹은 식단 기록]
  end
  V[(Neon 읽기 전용 뷰<br/>오늘 운동 부위 · 운동 시간)]
  subgraph WG["wger (공용 어댑터 adapters/wger.py)"]
    WT[몸무게<br/>내가 앱에 기록]
    ND[영양 일기]
    ING[식재료 영양 정보]
  end
  W1 -- 쓰기 --> V
  V -- 읽기 --> F1
  ING -- 읽기 --> F1
  F2 -- 쓰기 --> ND
  ND -- 읽기 --> W2
  WT -- 읽기 --> W2
  WT -- 읽기 --> F1
```

| 데이터 | 쓰는 쪽 | 읽는 쪽 | 단계 |
| --- | --- | --- | --- |
| wger 운동 사전 (공개) | 없음 (미리 받아 Neon에 저장) | 운동 | 1단계 |
| 오늘 운동 부위·시간 (Neon 뷰) | 운동 | 냉장고 | V2 |
| 몸무게 (wger, 개인) | 나 (wger 앱) | 운동, 냉장고 | 2단계 |
| 식재료 영양 정보 (wger, 공개) | 없음 | 냉장고 | V2 |
| 영양 일기 (wger, 개인) | 냉장고 (승인 후) | 운동 | V2 |

- 식단은 냉장고만 쓰고, 운동 데이터는 운동 에이전트만 씁니다. 남의 데이터는 읽기만 합니다.
- wger 개인 데이터는 팀 테스트 계정 하나와 고정 토큰(`.env`에만)으로 읽습니다. 두 에이전트가 JWT 리프레시 토큰을 따로 갱신하면 서로 무효로 만들 수 있기 때문입니다.
- 몸무게·식단은 디스코드 카드와 감사로그 원문에 넣지 않습니다.

## 시퀀스: 승인 · 실행 · 보상

멈춘 실행은 core의 Checkpointer에 저장돼 있고, 승인함에서 `Runner.decide`가 불리면 같은 thread로 이어서 돕니다. Checkpointer는 지금 메모리(`InMemorySaver`)라 서버를 끄면 멈춘 실행을 이어 갈 수 없습니다 (core에 적힌 한계).

```mermaid
sequenceDiagram
  autonumber
  participant SCH as 스케줄러
  participant RUN as core Runner
  participant G as 운동 그래프
  participant WX as Open-Meteo
  participant ME as 나 (승인함)
  participant CAL as Google Calendar
  participant MSG as Discord

  SCH->>RUN: 06:30 run_pending
  RUN->>RUN: collect → 오늘 날짜, 실행 생성 (VALIDATED)
  RUN->>G: gather → extract → decide → plan
  G->>WX: 19:00 예보 조회
  WX-->>G: 맑음
  G-->>RUN: ctx.request_approval(card) → interrupt
  RUN->>RUN: PLANNED → WAITING_APPROVAL, 승인함 열기
  ME->>RUN: decide(approved, by, choice="넣어 줘")
  RUN->>RUN: 결정 저장, EXECUTING, 같은 thread 재개
  G->>RUN: ctx.execute([일정 Step, 카드 Step])
  RUN->>CAL: find_existing(표식) 없음 → create
  CAL-->>RUN: event_id (표식 해시)
  RUN->>MSG: find_existing(표식) 없음 → post_card
  alt 카드 게시 성공
    MSG-->>RUN: message_id
    RUN->>CAL: verify(event_id)
    RUN->>MSG: verify(message_id)
    RUN->>RUN: SUCCEEDED
  else 카드 게시 실패
    MSG--xRUN: error
    RUN->>RUN: 지금: MANUAL_REQUIRED (일정이 남음)
    Note over RUN,CAL: ⏳ 보상 후: delete_event → 재조회 → COMPENSATED<br/>삭제도 실패하면 MANUAL_REQUIRED
  end
```

## 폴더 구조

운동 에이전트 코드는 `src/globee/agents/workout/` 안에만 있고, `src/globee/agents/__init__.py`의 `AGENTS`에 `WorkoutAgent()` 한 줄만 추가합니다. 새 에이전트는 `agents/fake.py`를 견본으로 삼습니다.

```text
src/globee/agents/workout/
├── __init__.py        # WorkoutAgent (Agent 계약 구현)
├── config.py          # WorkoutConfig (config_model)
├── state.py           # WorkoutState (TypedDict), Session, Plan
├── schema.py          # LLM 출력 스키마
├── prompts.py         # 추출 프롬프트
├── rules.py           # decide, 부위·슬롯·날씨 규칙 (순수 함수)
├── graph.py           # build_graph(ctx)
├── cards.py           # 승인 카드, 루틴 카드, 알림 문구 템플릿
├── store.py           # workout_* 테이블 읽기·쓰기 (SQL은 이 파일에만)
├── seed_exercises.py  # wger → workout_exercises
└── sql/
    └── 001_workout.sql
src/globee/adapters/
├── google_calendar.py # 있음. list(start, end) 추가
├── open_meteo.py      # 새로 만듦
└── discord.py         # 새로 만듦 (팀 공용 여부 합의)
tests/agents/workout/
├── test_rules.py
├── test_weather_rules.py
├── test_schema.py
├── test_accept.py
└── test_graph.py      # request_approval·execute를 바꿔 끼운 PlatformContext로 분기 시험
tests/adapters/
├── test_open_meteo.py
└── test_discord.py
```

- 웹 화면(기록 입력, 이번 주 현황, 몸무게, 설정)의 위치는 팀 웹 폴더가 생기면 정합니다.
- 개인 README(`agents/workout/README.md`)도 코드 옆(`src/globee/agents/workout/`)으로 옮길지 팀과 정합니다.

## 테스트 계획

규칙·스키마·`accept`는 DB와 외부 없이 바로 시험합니다. DB가 필요한 시험은 core 시험처럼 `DATABASE_URL`이 있을 때만 돌고, 임시 schema를 만들었다가 끝나면 rollback합니다. T1\~T8은 테스트 캘린더와 테스트 디스코드 채널로 돌립니다.

**단위 테스트**

| 파일 | 케이스 |
| --- | --- |
| `test_rules.py` | 어제 운동 → none · 3일 공백 → gap · 목표 달성 + 3일 공백 → none · 일요일 2/3회 → behind · 기록 없음 → 설치일 기준 · 빠진 부위 선택 · 다 했으면 가장 오래된 부위 · 빈 시간 없음 → 없음 · 방해 금지 시간 제외 |
| `test_weather_rules.py` | 맑음 + 유산소 → 야외 러닝 · 비 + 유산소 → 런닝머신 · 비 + 하체 → 헬스장 · 폭설 → 홈트 · 한파 → 홈트 · 임계값 경계값 |
| `test_schema.py` | 사전에 없는 운동 ID → 실패 · 무게 600 → 실패 · 세트 0 → 실패 · 없는 log\_id → 실패 · 세트·횟수·분 모두 없음 → 실패 · 정상 기록 통과 |
| `test_accept.py` | 분할에 없는 부위 → `InvalidInput` · 빈 글 → `InvalidInput` · 미래 날짜 → `InvalidInput` · 정상 → pending 저장 |
| `test_graph.py` | 승인 → execute에 Step 2개 · 거절 → execute 없음 · none → 승인 요청 없이 종료 · 빈 시간 없음 → 승인 요청 없이 종료 · "가볍게" → 분 절반 |

**시나리오 시험 T1\~T8**

| ID | 시험 | 기대 결과 | 실제 / 주입 |
| --- | --- | --- | --- |
| T1 | 3일 공백 → 승인 | 날씨 조회, 일정·카드 생성 후 verify, SUCCEEDED | 실제 |
| T2 | 3일 공백 → 거절 (쉴래) | REJECTED, 외부 변경 없음, 거절 이유 저장 | 실제 |
| T3 | 무게 600 같은 잘못된 기록 / 깨진 LLM 출력 | 재시도 2회 후 FAILED, 쓰기 없음, 기록 needs\_review | 기록은 실제, LLM 오류는 주입 |
| T4 | 같은 날 스케줄 2번 | 기존 실행 반환, 일정·카드 중복 없음 | 실제 |
| T5 | 같은 승인 재전송 / 권한 없는 승인 | 재전송은 `AlreadyDecided`, 권한 없는 승인은 거부 | 실제 |
| T6 | 날씨 timeout / 캘린더 쓰기 결과 모름 / 디스코드 게시 결과 모름 | 날씨는 FAILED, 캘린더는 해시 ID 조회 후 판단, 디스코드는 `LookupUnavailable` → MANUAL\_REQUIRED | 오류 주입 |
| T7 | 일정 생성 후 카드 게시 실패 | ⏳ 보상 후: 일정 삭제 후 재조회, COMPENSATED / 지금: MANUAL\_REQUIRED | 일정 생성·삭제는 실제, 카드 실패만 주입 |
| T8 | 일정 삭제도 실패 | MANUAL\_REQUIRED, 남은 event\_id와 복구 절차 기록 | 오류 주입 |

- T5의 "권한 없는 승인"은 core의 `decide`가 `by`(승인자)를 받지만 승인자 검증은 아직 없습니다. 승인 API 쪽 인증(⏳ core 예정)이 붙어야 시험할 수 있습니다.
- T7은 core에 보상이 붙어야 발제가 요구하는 COMPENSATED를 증빙할 수 있습니다.

추가: 24시간 지나 결정 → EXPIRED, 주간 목표 달성 주 → 승인 요청 0건, 폭설 예보 → 홈트 제안

## 구현 단계

개인화는 1단계, 2단계, V2로 나눕니다. **4일차에 T1\~T8이 끝나지 않았으면 2단계는 멈추고** 필수 기준부터 마칩니다. V2는 발제 기간이 끝난 뒤 실제로 쓰면서 진행합니다.

| 단계 | 내용 | 목적 |
| --- | --- | --- |
| **1단계** (이번 주) | `accept`, wger 사전 seed, LLM 추출·검증, 판단 규칙, Open-Meteo 날씨 규칙, 승인 → 캘린더 + 디스코드 카드, 기록 시 간식 +1 | 발제 필수 충족 |
| **2단계** (여유 있으면) | 승인 `choices` "가볍게"와 거절 이유, 친밀도 감소·컴백 간식(플랫폼과 함께), 친밀도별 말투 템플릿, 몸무게(wger에서 읽기)와 BMI 계산 | 개인화 맛보기 |
| **V2** (발제 이후) | 타이밍 학습 (요일×시간대별 승인·실제 운동 비율로 슬롯 점수), 실패 패턴 학습 (거절 이유가 몰리는 요일·시간 피하기), 주간·월간 어워즈 데이터, 냉장고 공유 뷰와 wger 영양 일기 연결 | 실제로 쓰면서 쌓인 데이터로 완성 |

- 학습은 몇 주치 기록이 쌓여야 의미가 있어서 V2로 미룹니다.
- 대신 1단계부터 제안 시각, 승인 결정·이유, 실제 기록 시각을 남겨 V2 학습의 재료를 쌓습니다.

**1단계 작업 순서**

1. `rules.py` + 단위 테스트 (DB·외부 불필요)
2. `config.py`, `accept` + `test_accept.py`, `sql/001_workout.sql`
3. `seed_exercises.py`로 wger 사전 준비, `schema.py` + `prompts.py` + `test_schema.py` (LLM은 스텁부터)
4. `open_meteo.py` 어댑터와 날씨 규칙
5. `graph.py` + `test_graph.py` (`fake.py`처럼 바꿔 끼운 `PlatformContext`)
6. `google_calendar.py`에 `list` 추가, `discord.py` 게시·삭제·조회를 테스트 계정으로 실제 호출
7. `AGENTS`에 등록하고 core `Runner`로 T1·T2 실행
8. T1\~T8 (T7은 core 보상이 붙은 뒤)

**core에 기대는 작업** (⏳ 팀 작업, 운동 에이전트는 이 순서와 별개로 기다리거나 같이 만듦)

- 보상 실행기 (역순 undo → 재조회 → COMPENSATED / MANUAL\_REQUIRED)
- `ctx.notify`와 outbox 발송
- 승인 API의 승인자 인증 (T5)
- 24시간 지나면 저절로 EXPIRED로 바꾸는 작업
- 노드별 감사로그

## 미정 사항

**튜터님 확인**

- [ ] 디스코드 루틴 카드 게시를 "승인 후 외부 상태 변경"으로 인정하는지

**팀 합의**

- [ ] 방해 금지 시간을 에이전트별로: 지금 공통 규칙(23:00\~08:00 알림은 08:00에 모아 보냄)이면 06:30 제안 알림이 08:00에 도착함. 운동은 23:00\~06:30 제안
- [ ] 디스코드 어댑터(`adapters/discord.py`)를 팀 공용으로 만들지, 담당은 누구인지
- [ ] 루틴 카드용 웹훅(`#오늘의-루틴`)을 core 알림 웹훅과 나누는 것, 변수 이름
- [ ] `google_calendar.py`에 일정 목록 읽기(`list`)를 추가하는 것 (승주님께 공유), 캘린더 공통 메서드 이름
- [x] core 보상·`ctx.notify`·승인자 인증·자동 만료: 필요한 사람이 core에 넣기로 함 (시작 전 이슈로 알리고, core PR은 한 명 리뷰)
- [x] 승인함·기록 입력 화면과 API: 내가 만들고 승주님이 리뷰
- [ ] 냉장고 지킴이와 공유할 Neon 읽기 전용 뷰의 필드, wger 영양 일기 협업 여부 (정린님 확인 중)
- [ ] 친밀도 계산을 플랫폼(웹)에 두는 것, 감소 수치
- [ ] 웹 화면 폴더 위치, 개인 README 위치
- [ ] `architecture.md`, 팀 README의 할 일 앱(Todoist)·햄스터·`agents/` 경로 표기를 고치는 시점
- [ ] 캐릭터·글로브 이름 확정

**내가 정할 것**

- [ ] 규칙 우선순위: 주간 목표를 채운 주에는 3일 공백이어도 조용히 있는 게 맞는지
- [ ] 날씨 임계값 기본값 (비 0.5mm/h, 폭설 1cm/h, 한파 −10°C)
- [ ] 날씨 조회 실패 시 FAILED로 끝낼지, 헬스장 기본값으로 계속할지
- [ ] 기록 하나가 검증에 실패하면 실행 전체를 멈출지, 그 기록만 빼고 진행할지
- [ ] 디스코드 중복 방지: Neon 게시 기록(기본안) 대 봇 토큰으로 채널 읽기
- [x] 루틴 전달: wger 루틴 대신 디스코드 루틴 카드로 확정 (wger는 운동 사전·몸무게·영양 일기 읽기에만 사용)
- [ ] 부위별 홈트 템플릿 내용
- [ ] wger 운동 데이터의 라이선스 표기 방법, Open-Meteo 출처 표기 위치
