<a id="readme-top"></a>

# 🏋️ 운동 에이전트 (`workout`)

헬스장 운동이 작심삼일로 끝나지 않게, 기록을 지켜보다가 필요할 때만 운동 일정을 제안하는 에이전트입니다.

> 담당: 이명지 · 상태: **기록 입력과 기본 운동 제안 구현** · 코드 위치: `src/globee/agents/workout/` · 자세한 설계: [운동 에이전트 설계 블루프린트](workout-agent-blueprint.md)
>
> 캐릭터 이름은 **핏 글로비**입니다. 캐릭터는 바뀔 수 있어서 이 문서는 주로 "운동 에이전트"로 부릅니다.

<details>
  <summary>목차</summary>
  <ol>
    <li><a href="#about">소개</a></li>
    <li><a href="#scenario">이렇게 씁니다</a></li>
    <li><a href="#how-it-works">동작 방식</a></li>
    <li><a href="#external-tools">외부 도구</a></li>
    <li><a href="#safety">안전장치</a></li>
    <li><a href="#getting-started">시작하기</a></li>
    <li><a href="#testing">시험 시나리오</a></li>
    <li><a href="#roadmap">로드맵</a></li>
    <li><a href="#structure">폴더 구조</a></li>
    <li><a href="#acknowledgments">참고</a></li>
  </ol>
</details>

<a id="about"></a>
## 소개

새로 시작한 운동은 사흘을 넘기기 어렵습니다. 운동 기록은 메모장에, 일정은 캘린더에, 날씨는 날씨 앱에 흩어져 있어서 "오늘 언제, 뭘 하지?"를 매번 직접 맞춰 봐야 합니다.

운동 에이전트는 우리 웹에 남긴 운동 기록을 매일 아침 확인합니다. 3일째 기록이 없거나 주간 목표에 뒤처질 때만, 이번 주에 빠진 부위를 골라 캘린더 빈 시간에 운동을 제안합니다. 승인하면 캘린더 일정을 만들고, 헬스장에서 보며 따라 할 **루틴 카드**를 디스코드로 보냅니다.

* **잘하고 있으면 조용히:** 주간 목표를 채운 주에는 말을 걸지 않습니다.
* **승인 전엔 아무것도 안 만듦:** 캘린더와 디스코드는 사람이 승인한 뒤에만 바뀝니다.
* **기록할 동기는 보상으로:** 운동을 기록하면 간식을 받고, 핏 글로비에게 주면 친밀도가 오릅니다. 3일 넘게 쉬면 글로비가 시무룩해지지만, 한 번 얻은 진화 단계는 잃지 않습니다.
* **추천하지 않음:** 루틴 카드는 지난번 기록을 보여 줄 뿐, 운동 강도나 무게를 새로 정하지 않습니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="scenario"></a>
## 이렇게 씁니다

| 언제 | 무슨 일이 생기나 |
| --- | --- |
| 처음 한 번 | 핏 글로비에게 분할(상체·하체·유산소·코어), 주간 목표 3회, 운동하기 좋은 시간, 동네, 키(BMI 계산용)를 설정 |
| 월요일 저녁 | 헬스 후 **상체** 버튼 + "벤치 5x5 60, 랫풀 4x10 45" 입력 → 간식 +1 |
| 화·수요일 | 기록 없음. 아직 3일이 안 돼서 조용함 |
| 목요일 06:30 (기상 시간) | 3일째 공백 → 이번 주 안 한 **하체**를 오늘 19:00에 제안. 글로비는 날개가 처짐 (친밀도 −5) |
| 승인하면 | 캘린더에 "[운동] 하체 60분", 디스코드에 루틴 카드(지난번 하체 기록). 운동 후 기록하면 컴백 간식 +2 |
| 피곤한 날 | "오늘은 쉴래 → 피곤" → 변경 없이 종료, 거절 이유만 기록 |
| 비 오는 일요일 | 주간 미달로 유산소 제안. 예보가 비라서 야외 러닝 대신 런닝머신 |
| 폭설·한파 | 헬스장 대신 홈트 제안 |
| 잘하는 주 | 한 번도 말 걸지 않음. 주간 목표 보너스로 글로비가 진화하고 주간 기록이 쌓임 |
| 2주 방치 | 글로비가 구석에서 졺 (7일째부터 하루 −10). 진화 단계는 그대로 |

승인 화면은 이렇게 보입니다.

```text
🏋️ 3일째 기록이 없어요 · 이번 주 1/3회
오늘 19:00 하체 60분, 어때요?

만들 것
- 캘린더: 19:00~20:00 "[운동] 하체 60분"
- 디스코드: 오늘의 루틴 카드

[넣어 줘]  [가볍게 (30분)]  [오늘은 쉴래 ▾ 피곤 / 바쁨 / 아픔]
```

일주일 전체 시나리오는 [블루프린트의 "실제 사용 시나리오"](workout-agent-blueprint.md#실제-사용-시나리오)에 있습니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="how-it-works"></a>
## 동작 방식

운동 에이전트는 core의 `Agent` 계약(`src/globee/core/contract.py`)을 구현합니다. 실행 생성, 멈춤·재개, 승인 저장, 외부 쓰기 실행, 상태 전이는 core가 맡습니다.

```text
0. 기록      우리 웹 입력 → accept가 검증해 Neon에 저장 (실행은 하지 않음)
1. 감지      매일 06:30 KST 스케줄 → collect가 오늘 날짜 1건 반환 (business_key = 날짜 → 하루 한 번)
2. 수집      Neon의 운동 기록 + 오늘·내일 캘린더 일정, 설정은 ctx.config
3. 추출      새 기록 원문을 LLM이 운동·세트·횟수·무게로 구조화 → 스키마 + wger 운동 사전으로 검증
4. 판단      규칙: 주간 목표 달성이면 조용히(SKIPPED) / 3일 공백 / 주간 미달
5. 계획      빠진 부위 → 빈 시간(일정 앞뒤 60분, 평일 21:30까지) → 그 시각 날씨 예보로 장소·형태 결정
6. 승인      ctx.request_approval로 멈춤 → 승인함 카드 → 넣어 줘 / 가볍게 / 쉴래
7. 실행      ctx.execute([캘린더 일정 Step, 디스코드 카드 Step]) → core가 중복 확인 후 쓰고 재조회
```

**판단은 규칙 코드가 합니다.** LLM은 기록 원문을 구조화하는 일만 하고, 말을 걸지, 언제 무엇을 할지는 `rules.py`의 순수 함수가 정합니다.

| 날씨 예보 (제안 시각) | 근력 (상체·하체·코어) | 유산소 |
| --- | --- | --- |
| 맑음·흐림 | 헬스장 | 야외 러닝 |
| 비 | 헬스장 | 런닝머신 |
| 예보를 못 읽음 | 헬스장 | 런닝머신 |
| 폭설·한파 | 홈트 | 홈트 |

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="external-tools"></a>
## 외부 도구

| 구분 | 도구 | 역할 | 쓰기 (승인 후) | 보상 |
| --- | --- | --- | --- | --- |
| 필수 1 | [Open-Meteo](https://open-meteo.com) | 제안 시각의 시간별 예보로 유산소 형태·홈트 결정 | 읽기 | - |
| 필수 2 | Google Calendar | 빈 시간 찾기, 운동 일정 | ✅ | 일정 삭제 |
| 필수 3 | Discord | 헬스장에서 볼 루틴 카드 | ✅ | 메시지 삭제 |
| 내부 | Neon (팀 공용 DB) | 운동 기록, 몸무게·체지방률·골격근량, 디스코드 게시 기록 | - | DB 트랜잭션 |
| 내부 | [wger](https://wger.de) 운동 사전 | LLM 추출 검증 기준표 (미리 받아 Neon에 저장) | - | - |
| 2단계·V2 | wger 개인 데이터 | 몸무게 읽기(2단계), 냉장고가 쓴 영양 일기 읽기(V2) | 읽기 | - |

> **캘린더와 메신저는 바꿀 수 있습니다.** 에이전트는 어댑터를 직접 부르지 않고 `ctx.execute`에 Step만 넘깁니다. 캘린더는 기존 `GoogleCalendar`의 메서드 모양(`get`, `create`, `delete`, `find`, `busy`)을, 메신저는 `post`, `delete`, `get`과 "메시지를 지울 수 있는지"를 공통 모양으로 삼아 iPhone 캘린더나 Telegram·KakaoTalk 어댑터를 추가합니다. 지울 수 없는 메신저(KakaoTalk 나에게 보내기)는 정정 메시지로 보상합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="safety"></a>
## 안전장치

| 상황 | 처리 |
| --- | --- |
| 승인 전 | 캘린더·디스코드 변경 없음 |
| 같은 날 두 번 실행 | core가 `runs`의 unique 키로 기존 실행 반환, 일정·카드 중복 없음 |
| 잘못된 기록 입력 (분할에 없는 부위, 미래 날짜) | `accept`가 `InvalidInput`으로 접수하지 않음 |
| 이상한 기록 (예: 무게 600kg) | LLM 추출 검증 실패 → 2회 재시도 → FAILED, 쓰기 없음, 기록에 "확인 필요" 표시, 웹에서 다시 적어 달라고 알림 |
| 날씨 예보를 못 읽을 때 | 실내 운동으로 계속 제안 (유산소는 런닝머신, 나머지는 헬스장) |
| 캘린더 쓰기 결과를 모를 때 | 표식의 해시를 일정 ID로 써서, 조회해 보고 없을 때만 한 번 더 보냄 |
| 디스코드 게시 결과를 모를 때 | 웹훅은 메시지 검색이 안 됨 → 보내기 전 Neon에 남긴 게시 기록으로 판단, 불명확하면 MANUAL_REQUIRED |
| 일정 생성 후 카드 게시 실패 | 확실한 거절은 일정 삭제 후 재조회하여 COMPENSATED. 게시 결과 불명은 일정을 보존하고 MANUAL_REQUIRED |
| 몸무게·체지방률·골격근량·BMI | LLM, 승인 카드, 루틴 카드, 알림, 감사로그 원문에 넣지 않음. 2단계의 몸 리포트에만 넣어 `#운동` 채널로 보냄 (발제 기간에는 예시 데이터) |

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="getting-started"></a>
## 시작하기

기록을 저장하면 바로 추출하고, 06:30 서울 시각의 정기 실행에서만 하루 한 번 운동 제안을 확인합니다. 승인을 요청하면 공통 알림 대기열에 등록되며 실제 발송 시각에는 방해 금지 설정이 적용됩니다. 처음 설치하거나 꺼진 핏 글로비를 다시 켠 서울 날짜부터 운동 목표를 7일씩 셉니다. 첫 3일에는 운동 제안을 보내지 않습니다.

기본 제안은 선호 시간대와 캘린더 빈 시간을 사용합니다. 루틴 카드에는 같은 부위의 마지막 구조화 기록을 보여 줍니다. 운동 시간에 걸치는 Open-Meteo 예보를 기준으로 장소를 정하며 조회에 실패하면 실내를 제안합니다. 승인 카드에서 가볍게를 고르면 근력 30분, 유산소 15분으로 일정을 줄입니다. 홈트에는 부위별 맨몸 운동을 표시합니다. 이전 설치의 설치 시각은 마이그레이션 시각으로 채웁니다.

### 사전 준비

* Google Calendar 서비스 계정 (테스트 캘린더를 서비스 계정에 공유)
* Discord 테스트 서버와 `#운동` 채널의 웹훅 URL. 알림과 루틴 카드를 이 채널 하나로 보냅니다.
* Neon 연결 문자열 (팀 공용)
* 사용할 LLM API 키
* Open-Meteo는 키가 필요 없습니다.

### 환경 변수

팀 `.env.example`을 `.env`로 복사한 뒤, 운동 에이전트는 아래 값을 씁니다.

```env
DATABASE_URL=your-neon-url
GOOGLE_SERVICE_ACCOUNT_FILE=./secrets/sa.json
GOOGLE_CALENDAR_ID=xxxx@group.calendar.google.com
LLM_API_KEY=your-llm-key
LLM_MODEL=your-model
DISCORD_WEBHOOK_WORKOUT=your-webhook-url
```

> 웹훅 주소를 알면 누구나 글을 올릴 수 있으니 비밀번호처럼 다룹니다.

### 운동 에이전트 설치

`PUT /workspaces/{ws}/agents/workout`으로 설치할 때 `config.lat`와 `config.lon`을 함께 보냅니다. 두 좌표는 필수이며 자동 설치에 포함할 때도 설치별 값을 전달해야 합니다. 아래 좌표는 테스트용 예시입니다.

```json
{
  "config": {
    "lat": 37.5,
    "lon": 127.0
  }
}
```

### 운동 사전 준비

스키마를 적용한 뒤 `uv run python -m globee.agents.workout.seed_exercises`를 실행합니다. wger에 연결하지 않는 환경에서는 `--file /path/to/exerciseinfo.json`으로 미리 준비한 wger 응답을 읽을 수 있습니다. 파일은 배열 또는 `results` 배열을 포함한 응답 객체입니다. 운동 ID 기준으로 추가·갱신하므로 다시 실행해도 운동이 중복되지 않습니다.

운동 데이터 출처는 [wger](https://wger.de/)입니다. 실제 데이터를 배포하거나 옮길 때는 원본 운동과 번역별 작성자 및 라이선스 정보를 보존하세요. 사전이 비어 있으면 운동 원문은 `pending`으로 보존되고 추출은 사전 준비 후 정기 실행에서 이어집니다.

### 기록 화면

API 서버의 `/workout`에서 API 접속 토큰으로 내 글로브를 불러옵니다. 기록 입력과 빠진 항목 답변, 일정 승인과 거절을 같은 화면에서 처리합니다. 토큰은 열린 탭에서만 사용합니다. 같은 입력을 네트워크 오류 뒤 다시 보내면 입력 키를 재사용합니다. 저장된 새 기록에는 공통 간식 보상이 한 번 적립됩니다.

### 설치와 시험 (팀 공통)

```bash
uv sync
uv run pytest
```

`tests/agents/workout/test_workout_e2e.py`는 빈 테스트 스키마에 운동을 넣고, 화면이 부르는 API로 접수·되묻기·승인까지 실행합니다. 실제 캘린더·Discord 어댑터는 루프백 HTTP 테스트 서버로만 요청합니다. 승인 알림과 루틴 카드의 건수를 각각 확인합니다. 실제 테스트 목적지 확인은 #108에서 추적합니다.

`DATABASE_URL`이 없으면 DB가 필요한 시험은 건너뜁니다. DB 시험은 임시 schema를 만들었다가 끝나면 rollback합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="testing"></a>
## 시험 시나리오

| ID | 시험 | 기대 결과 | 실제 / 주입 |
| --- | --- | --- | --- |
| T1 | 3일 공백 → 승인 | 날씨 조회, 일정·카드 생성 후 재조회, SUCCEEDED | 실제 |
| T2 | 3일 공백 → 거절 | REJECTED, 외부 변경 없음, 거절 이유 저장 | 실제 |
| T3 | 잘못된 기록 / 깨진 LLM 출력 | 재시도 2회 후 FAILED, 쓰기 없음, 다시 적어 달라는 알림 | 기록 실제, LLM 오류 주입 |
| T4 | 같은 날 스케줄 2번 | 중복 없음 | 실제 |
| T5 | 같은 승인 재전송 / 권한 없는 승인 | 재전송 409, 내 글로브가 아닌 승인 403 (core API로 시험) | 실제 |
| T6 | 날씨 timeout / 캘린더·디스코드 쓰기 결과 모름 | 날씨는 실내 운동으로 바꿔 승인 대기까지 계속, 쓰기는 조회 후 판단 | 오류 주입 |
| T7 | 일정 생성 후 카드 게시 실패 | 일정 삭제 후 재조회, COMPENSATED (core 보상 후) | 일정 생성·삭제 실제, 카드 실패 주입 |
| T8 | 일정 삭제도 실패 | MANUAL_REQUIRED, 복구 절차 기록 | 오류 주입 |

결과는 구현 후 실제 호출 / 오류 주입 여부와 함께 기록합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="roadmap"></a>
## 로드맵

- [ ] **1단계 (발제 필수)**
    - [ ] 판단 규칙 + 단위 테스트
    - [ ] 설정(`config_model`), 기록 접수(`accept`), `workout_*` 테이블
    - [ ] wger 사전 seed, LLM 추출·검증
    - [x] Open-Meteo 어댑터와 날씨 규칙
    - [ ] 그래프 + 바꿔 끼운 `PlatformContext`로 분기 시험
    - [ ] 캘린더 `busy` 연결, 디스코드 어댑터, 실제 연동
    - [ ] `AGENTS`에 등록하고 core `Runner`로 T1~T8
- [ ] **2단계 (여유 있으면)**
    - [ ] 승인 `choices` "가볍게"와 거절 이유
    - [ ] 친밀도 감소(3일째부터)·컴백 간식 (플랫폼과 함께)
    - [ ] 친밀도별 말투 템플릿
    - [ ] 인바디 값(몸무게·체지방률·골격근량) 웹 입력, BMI 계산
    - [ ] 목표 모드(근력·체력·유지), 몸무게 대비 힘
    - [ ] 흐름 그래프, 몸무게가 갑자기 줄면 가벼운 운동 제안
    - [ ] 몸 리포트(표와 그래프)를 `#운동` 채널로 보내기
- [ ] **V2 (발제 이후, 실제로 쓰면서)**
    - [ ] 타이밍 학습: 잘 지키는 요일·시간대 우선
    - [ ] 실패 패턴 학습: 거절이 몰리는 요일·시간 피하기
    - [ ] 주간·월간 어워즈 데이터
    - [ ] 냉장고 지킴이와 공유할 읽기 전용 뷰, wger 영양 일기 연결

> 4일차에 T1~T8이 끝나지 않았으면 2단계는 멈추고 필수 기준부터 마칩니다. V2는 발제 기간이 끝난 뒤 진행합니다. T7은 core의 보상 기능이 붙어야 증빙할 수 있습니다. T5의 권한 없는 승인은 core API(`#26`)의 글로브 주인 검사로 시험합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="structure"></a>
## 폴더 구조

```text
src/globee/agents/workout/
├── __init__.py        # WorkoutAgent (Agent 계약 구현)
├── config.py          # WorkoutConfig (config_model)
├── state.py           # WorkoutState (TypedDict), Session, Plan
├── schema.py          # LLM 출력 스키마
├── prompts.py         # 추출 프롬프트
├── rules.py           # 판단·부위·슬롯·날씨 규칙 (순수 함수)
├── graph.py           # build_graph(ctx)
├── cards.py           # 승인 카드, 루틴 카드, 알림 문구
├── followup.py        # 빠진 것 찾기, 답 채우기 (순수 함수)
├── models.py          # workout_* 테이블 (SQLAlchemy 모델, 탐지견과 같은 방식)
├── seed_exercises.py  # wger → workout_exercises
└── sql/               # 001_workout.sql, 002_workout_questions.sql
src/globee/adapters/
├── google_calendar.py # 있음. busy로 바쁜 시간 읽기
├── open_meteo.py      # 새로 만듦
└── discord.py         # 새로 만듦 (팀 공용, 승주님 담당)
tests/agents/workout/
tests/adapters/
```

`src/globee/agents/__init__.py`의 `AGENTS`에 `WorkoutAgent()` 한 줄을 추가해 등록합니다. 웹 화면 위치와 이 README의 위치(코드 옆으로 옮길지)는 팀과 정합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="acknowledgments"></a>
## 참고

* [Open-Meteo](https://open-meteo.com): 날씨 예보 데이터 (CC BY 4.0)
* [wger](https://wger.de): 운동·근육 목록. 운동 데이터는 항목별 Creative Commons 라이선스를 따릅니다.
* [운동 에이전트 설계 블루프린트](workout-agent-blueprint.md)
* [실제 날씨 → 스노우볼 · 방 창문 연출 설계](weather-effects.md)

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>
