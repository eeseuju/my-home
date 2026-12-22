<a id="readme-top"></a>

# 🏋️ 운동 에이전트 (`workout`)

헬스장 운동이 작심삼일로 끝나지 않게, 기록을 지켜보다가 필요할 때만 운동 일정을 제안하는 에이전트입니다.

> 담당: 이명지 · 상태: **설계 완료, 구현 전** · 자세한 설계: [운동 에이전트 설계 블루프린트](../../docs/workout-agent-blueprint.md)
>
> 캐릭터 이름(글로비 등)은 바뀔 수 있어서 이 문서는 "운동 에이전트"로 부릅니다.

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

운동 에이전트는 우리 웹에 남긴 운동 기록을 매일 아침 확인합니다. 3일째 기록이 없거나 주간 목표에 뒤처질 때만, 이번 주에 빠진 부위를 골라 캘린더 빈 시간에 운동을 제안합니다. 승인하면 캘린더 일정을 만들고, 헬스장에서 보며 따라 할 **루틴 카드**를 메신저로 보냅니다.

* **잘하고 있으면 조용히:** 주간 목표를 채운 주에는 말을 걸지 않습니다.
* **승인 전엔 아무것도 안 만듦:** 캘린더와 메신저는 사람이 승인한 뒤에만 바뀝니다.
* **기록할 동기는 보상으로:** 운동을 기록하면 간식을 받고, 운동 글로비에게 주면 친밀도가 오릅니다.
* **추천하지 않음:** 루틴 카드는 지난번 기록을 보여 줄 뿐, 운동 강도나 무게를 새로 정하지 않습니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="scenario"></a>
## 이렇게 씁니다

| 언제 | 무슨 일이 생기나 |
| --- | --- |
| 처음 한 번 | 운동 글로비에게 분할(상체·하체·유산소·코어), 주간 목표 3회, 운동하기 좋은 시간, 동네를 설정 |
| 월요일 저녁 | 헬스 후 **상체** 버튼 + "벤치 5x5 60, 랫풀 4x10 45" 입력 → 간식 +1 |
| 화·수요일 | 기록 없음. 아직 3일이 안 돼서 조용함 |
| 목요일 08:30 | 3일째 공백 → 이번 주 안 한 **하체**를 오늘 19:00에 제안 |
| 승인하면 | 캘린더에 "하체 60분", 디스코드에 루틴 카드(지난번 하체 기록) |
| 피곤한 날 | "오늘은 쉴래 → 피곤" → 변경 없이 종료, 거절 이유만 기록 |
| 비 오는 일요일 | 주간 미달로 유산소 제안. 예보가 비라서 야외 러닝 대신 런닝머신 |
| 폭설·한파 | 헬스장 대신 홈트 제안 |
| 잘하는 주 | 한 번도 말 걸지 않음. 글로비가 진화하고 주간 기록이 쌓임 |

승인 화면은 이렇게 보입니다.

```text
🏋️ 3일째 기록이 없어요 · 이번 주 1/3회
오늘 19:00 하체 60분, 어때요?

만들 것
- 캘린더: 19:00~20:00 "하체 60분"
- 디스코드: 오늘의 루틴 카드

[넣어 줘]  [가볍게 30분만]  [오늘은 쉴래 ▾ 피곤 / 바쁨 / 아픔]
```

일주일 전체 시나리오는 [블루프린트의 "실제 사용 시나리오"](../../docs/workout-agent-blueprint.md#실제-사용-시나리오)에 있습니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="how-it-works"></a>
## 동작 방식

```text
1. 감지      매일 08:30 KST 스케줄 (thread_id = workout:날짜 → 하루 한 번)
2. 수집      Neon의 운동 기록·설정 + 오늘·내일 캘린더 일정
3. 추출      새 기록 원문을 LLM이 운동·세트·횟수·무게로 구조화 → 스키마 + wger 운동 사전으로 검증
4. 판단      규칙: 주간 목표 달성이면 조용히 / 3일 공백 / 주간 미달
5. 계획      빠진 부위 → 빈 시간 → 그 시각 날씨 예보로 장소·형태 결정
6. 승인      interrupt로 멈춤 → 승인함 카드 → 넣어 줘 / 가볍게 / 쉴래
7. 실행      캘린더 운동 일정 → 메신저 루틴 카드
             (카드 실패 시 일정 삭제 → 재조회 / 삭제도 실패 시 MANUAL_REQUIRED)
8. 확인·통지 재조회로 반영 확인 → 결과 알림
```

**판단은 규칙 코드가 합니다.** LLM은 기록 원문을 구조화하는 일만 하고, 말을 걸지, 언제 무엇을 할지는 `rules.py`의 순수 함수가 정합니다.

| 날씨 예보 (제안 시각) | 근력 (상체·하체·코어) | 유산소 |
| --- | --- | --- |
| 맑음·흐림 | 헬스장 | 야외 러닝 |
| 비 | 헬스장 | 런닝머신 |
| 폭설·한파 | 홈트 | 홈트 |

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="external-tools"></a>
## 외부 도구

| 구분 | 도구 | 역할 | 쓰기 (승인 후) | 보상 |
| --- | --- | --- | --- | --- |
| 필수 1 | [Open-Meteo](https://open-meteo.com) | 제안 시각의 시간별 예보로 유산소 형태·홈트 결정 | 읽기 | - |
| 필수 2 | 캘린더 (기본 Google Calendar) | 빈 시간 찾기, 운동 일정 | ✅ | 일정 삭제 |
| 필수 3 | 메신저 (테스트 Discord) | 헬스장에서 볼 루틴 카드 | ✅ | 메시지 삭제 |
| 내부 | Neon (팀 공용 DB) | 운동 기록, 설정, 몸무게 | - | DB 트랜잭션 |
| 내부 | [wger](https://wger.de) 운동 사전 | LLM 추출 검증 기준표 (미리 받아 Neon에 저장) | - | - |

> **캘린더와 메신저는 바꿀 수 있습니다.** 에이전트는 `CalendarPort`, `MessengerPort` 인터페이스만 쓰고, Google/iPhone 캘린더나 Discord/Telegram/KakaoTalk은 어댑터를 추가해 바꿉니다. 메신저는 "메시지를 지울 수 있는지"를 알려 주고, 지울 수 없는 메신저(KakaoTalk 나에게 보내기)는 정정 메시지로 보상합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="safety"></a>
## 안전장치

| 상황 | 처리 |
| --- | --- |
| 승인 전 | 캘린더·메신저 변경 없음 |
| 같은 날 두 번 실행 | 기존 실행 반환, 일정·카드 중복 없음 |
| 이상한 기록 (예: 무게 600kg) | 검증 실패 → 2회 재시도 → FAILED, 쓰기 없음, 기록에 "확인 필요" 표시 |
| 캘린더 쓰기 timeout | 업무 키(`run_id`)로 먼저 찾아 보고 판단, 무조건 재전송하지 않음 |
| 디스코드 쓰기 timeout | 웹훅은 메시지 검색이 안 돼서 결과가 불명확하면 MANUAL_REQUIRED |
| 카드 게시 실패 | 만든 일정 삭제 → 재조회 → COMPENSATED |
| 몸무게·BMI | LLM, 루틴 카드, 감사로그 원문에 남기지 않음 |

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="getting-started"></a>
## 시작하기

> 🚧 구현 전이라 설치·실행 명령은 구현 후 채웁니다. 아래는 필요한 준비물과 환경 변수 초안입니다.

### 사전 준비

* Google Calendar 서비스 계정 (테스트 캘린더를 서비스 계정에 공유)
* Discord 테스트 서버와 루틴 카드용 채널의 웹훅 URL
* Neon 연결 문자열 (팀 공용)
* 사용할 LLM API 키
* Open-Meteo는 키가 필요 없습니다.

### 환경 변수 (초안)

팀 공용 `.env`에 아래를 추가하는 것을 제안합니다. 변수명은 팀 합의 후 확정합니다.

```env
CALENDAR_PROVIDER=google              # google | icloud
GOOGLE_SERVICE_ACCOUNT_FILE=./secrets/sa.json
GOOGLE_CALENDAR_ID=xxxx@group.calendar.google.com
MESSENGER_PROVIDER=discord            # discord | telegram | kakao
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/your-id/your-token
DATABASE_URL=postgresql://user:password@your-neon-host/dbname
LLM_API_KEY=your-llm-key
```

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="testing"></a>
## 시험 시나리오

| ID | 시험 | 기대 결과 | 실제 / 주입 |
| --- | --- | --- | --- |
| T1 | 3일 공백 → 승인 | 날씨 조회, 일정·카드 생성 후 재조회, SUCCEEDED | 실제 |
| T2 | 3일 공백 → 거절 | REJECTED, 외부 변경 없음 | 실제 |
| T3 | 잘못된 기록 / 깨진 LLM 출력 | 재시도 2회 후 FAILED, 쓰기 없음 | 기록 실제, LLM 오류 주입 |
| T4 | 같은 날 스케줄 2번 | 중복 없음 | 실제 |
| T5 | 같은 승인 재전송 / 자격증명 없는 승인 | 둘 다 거부 | 실제 |
| T6 | 날씨 timeout / 캘린더 쓰기 timeout | 제한된 재시도, 쓰기는 조회 후 판단 | 오류 주입 |
| T7 | 일정 생성 후 카드 게시 실패 | 일정 삭제 후 재조회, COMPENSATED | 일정 생성·삭제 실제, 카드 실패 주입 |
| T8 | 일정 삭제도 실패 | MANUAL_REQUIRED, 복구 절차 기록 | 오류 주입 |

결과는 구현 후 실제 호출 / 오류 주입 여부와 함께 기록합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="roadmap"></a>
## 로드맵

- [ ] **1단계 (발제 필수)**
    - [ ] 판단 규칙 + 단위 테스트
    - [ ] wger 사전 seed, LLM 추출·검증
    - [ ] Open-Meteo 어댑터와 날씨 규칙
    - [ ] 그래프 + FakeContext 테스트
    - [ ] 캘린더·디스코드 실제 연동, 승인 → 실행 → 보상
    - [ ] 기록 입력 화면, 기록 시 간식 +1
    - [ ] T1~T8
- [ ] **2단계 (개인화)**
    - [ ] 승인 버튼 "가볍게 / 쉴래 + 이유"
    - [ ] 친밀도별 말투 템플릿
    - [ ] 몸무게 입력과 BMI 계산
- [ ] **3단계 (실제로 쓰면서)**
    - [ ] 타이밍 학습: 잘 지키는 요일·시간대 우선
    - [ ] 실패 패턴 학습: 거절이 몰리는 요일·시간 피하기
    - [ ] 주간·월간 어워즈 데이터
    - [ ] 냉장고 지킴이와 공유할 읽기 전용 뷰

> 4일차에 T1~T8이 끝나지 않았으면 3단계는 멈추고 필수 기준부터 마칩니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="structure"></a>
## 폴더 구조

```text
agents/workout/
├── README.md        # 이 문서
├── __init__.py      # WorkoutAgent (플랫폼 계약 구현)
├── state.py         # WorkoutState, Profile, Session, Plan
├── schema.py        # LLM 출력 스키마
├── prompts.py       # 추출 프롬프트
├── rules.py         # 판단·부위·슬롯·날씨 규칙 (순수 함수)
├── graph.py         # build_graph(ctx)
├── cards.py         # 승인 카드, 루틴 카드, 알림 문구
└── store.py         # Neon workout_* 테이블
web/agents/workout/  # Model.jsx, Panel.jsx (기록 입력, 이번 주 현황)
tests/agents/workout/
```

공용 어댑터(`adapters/weather`, `adapters/calendar`, `adapters/messenger`)는 팀 합의 후 위치와 담당을 정합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>

<a id="acknowledgments"></a>
## 참고

* [Open-Meteo](https://open-meteo.com): 날씨 예보 데이터 (CC BY 4.0)
* [wger](https://wger.de): 운동·근육 목록. 운동 데이터는 항목별 Creative Commons 라이선스를 따릅니다.
* [운동 에이전트 설계 블루프린트](../../docs/workout-agent-blueprint.md)

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>
