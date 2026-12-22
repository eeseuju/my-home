<a id="readme-top"></a>

<p align="right"><strong>한국어</strong> | <a href="README.en.md">English</a></p>

[![Contributors][contributors-shield]][contributors-url]
[![Issues][issues-shield]][issues-url]
[![License][license-shield]][license-url]

<br />
<div align="center">
  <a href="https://github.com/mjlee0914/my-home">
    <img src="images/logo.png" alt="우리 집 로고" width="96" height="96">
  </a>

  <h1 align="center">🏠 우리 집 (Agent House)</h1>

  <p align="center">
    집 안의 물건이 각자 일하는 에이전트인 개인 Life OS.
    <br />
    강아지는 전세사기를 맡고, 펭귄 냉장고는 상한 음식을 골라내고, 햄스터는 작심삼일을 막아 줍니다.
    <br />
    <br />
    <a href="docs/architecture.md"><strong>아키텍처 문서 »</strong></a>
    <br />
    <br />
    <a href="#usage">데모 실행</a>
    &middot;
    <a href="https://github.com/mjlee0914/my-home/issues/new?labels=bug">버그 제보</a>
    &middot;
    <a href="https://github.com/mjlee0914/my-home/issues/new?labels=enhancement">기능 제안</a>
  </p>
</div>

<details>
  <summary>목차</summary>
  <ol>
    <li>
      <a href="#about-the-project">프로젝트 소개</a>
      <ul>
        <li><a href="#agents">에이전트</a></li>
        <li><a href="#current-status">진행 상황</a></li>
        <li><a href="#built-with">사용 기술</a></li>
      </ul>
    </li>
    <li>
      <a href="#how-it-works">동작 방식</a>
      <ul>
        <li><a href="#architecture">구조</a></li>
        <li><a href="#workflow">워크플로우</a></li>
        <li><a href="#external-tools">외부 도구</a></li>
        <li><a href="#safety">안전장치</a></li>
      </ul>
    </li>
    <li>
      <a href="#getting-started">시작하기</a>
      <ul>
        <li><a href="#prerequisites">사전 준비</a></li>
        <li><a href="#installation">설치</a></li>
      </ul>
    </li>
    <li><a href="#usage">사용법</a></li>
    <li><a href="#testing">시험 시나리오</a></li>
    <li><a href="#roadmap">로드맵</a></li>
    <li><a href="#project-structure">폴더 구조</a></li>
    <li><a href="#contributing">기여 방법</a></li>
    <li><a href="#team">팀</a></li>
    <li><a href="#license">라이선스</a></li>
    <li><a href="#acknowledgments">참고 및 감사</a></li>
  </ol>
</details>



<!-- ABOUT THE PROJECT -->
<a id="about-the-project"></a>
## 프로젝트 소개

[![우리 집 메인 화면][product-screenshot]](images/main.png)

> 🚧 **초안:** 이 화면은 예시 데이터로 만든 초기 프로토타입입니다. 최종 디자인, 3D 모델, 기능은 바뀔 수 있습니다.

생활 속 반복 업무는 여러 앱에 흩어져 있습니다. 전세 매물 하나를 확인하려면 실거래가 사이트, 건축물대장, 메모장, 캘린더를 오가야 하고, 냉장고 속 유통기한은 기억에만 의존하고, 새로 시작한 운동은 사흘을 넘기기 어렵습니다.

**우리 집**은 이런 일을 집 안의 물건 하나하나에 맡깁니다. 3D로 된 내 방에서 강아지, 펭귄 냉장고, 햄스터를 누르면 그 안의 에이전트가 깨어나 일하고, 외부 시스템을 바꾸기 전에는 반드시 카카오톡으로 사람에게 먼저 묻습니다.

* **각자 실제로 쓸 에이전트:** 팀원 세 명이 자기 생활에 필요한 에이전트를 하나씩 만듭니다.
* **집이 공통 기능을 책임집니다:** 승인, 카톡 알림, 감사로그, 실패 시 되돌리기는 플랫폼이 제공하고, 에이전트는 정해진 계약만 지키면 꽂힙니다.
* **멈출 때를 압니다:** 외부 변경 전에는 멈추고, 중간에 실패하면 이미 바꾼 것을 되돌리며, 되돌릴 수 없으면 사람에게 넘깁니다.

<a id="agents"></a>
### 에이전트

| 집 안의 물건 | 에이전트 | 하는 일 | 담당 |
| --- | --- | --- | --- |
| 🐕 강아지 (하트 쿠션) | **전세사기 탐지견** | 지역이나 매물 글을 받아 국토부 실거래가·건축물대장으로 전세가율과 건물 용도를 검사하고, 승인하면 집보기 일정과 계약 전 할 일을 만듭니다 | 이승주 |
| 🐧 펭귄 냉장고 | **냉장고 지킴이 펭귄** | 유통기한과 식품 회수 정보를 보고 "이거 버려 / 오늘 먹어 / 괜찮아"를 알려 줍니다 | 원정린 |
| 🐹 햄스터 (책상 위 쳇바퀴) | **작심삼일 햄스터** | 필라테스·러닝·등산·헬스·PT·복싱처럼 내가 등록한 운동을 지켜보다가, 3일째 기록이 없거나 주간 목표에 뒤처지면 빈 시간에 운동 일정을 제안합니다. 승인하면 캘린더 일정과 준비물 할 일을 만들고, 잘하고 있으면 조용히 있습니다 | 이명지 |

> 평가용 대표 Use Case는 **전세사기 탐지견**입니다. 외부 도구 3종, 사람 승인, 보상, T1~T8 시험을 이 흐름으로 증빙합니다.

<a id="current-status"></a>
### 진행 상황

| 항목 | 상태 |
| --- | --- |
| 3D 집 프로토타입 (방, 강아지·펭귄 냉장고·햄스터 클릭, 예시 패널) | ✅ 완료 (예시 데이터) |
| 실시간 팀 메모판 (프로토타입 벽면) | ✅ 완료 |
| 아키텍처·에이전트 계약 설계 | ✅ 초안 ([docs/architecture.md](docs/architecture.md)) |
| 공통 플랫폼 (승인, 카톡 outbox, 감사로그, 보상, 스케줄러) | 🚧 구현 예정 |
| 전세사기 탐지견 그래프와 외부 연동 | 🚧 구현 예정 |
| 냉장고 지킴이 펭귄, 작심삼일 햄스터 | 🚧 구현 예정 |
| T1~T8 시나리오 시험 | ⏳ 예정 |

<a id="built-with"></a>
### 사용 기술

* [![Python][Python-badge]][Python-url]
* [![LangGraph][LangGraph-badge]][LangGraph-url]
* [![FastAPI][FastAPI-badge]][FastAPI-url]
* [![React][React-badge]][React-url]
* [![Three.js][Three-badge]][Three-url]
* [React Three Fiber](https://r3f.docs.pmnd.rs/) + [drei](https://drei.docs.pmnd.rs/)

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- HOW IT WORKS -->
<a id="how-it-works"></a>
## 동작 방식

<a id="architecture"></a>
### 구조

```text
web/ (3D 우리 집) ──▶ platform/api ──▶ runner (LangGraph 실행·재개)
                                         │
                        ┌────────────────┼────────────────┐
                    agents/dog      agents/fridge     agents/workout
                        │  ctx로만 접근 (승인·카톡·감사·보상)
                        ▼
                    adapters/ (공공데이터, Google Calendar, 할 일 앱, 카카오톡)
```

* **집 (`platform/`)**: 승인 토큰, 카톡 발송과 방해 금지, 감사로그, do/undo 보상, 스케줄러를 제공합니다. 특정 에이전트 이름을 모릅니다.
* **가구 (`agents/{name}/`)**: 각자 자기 폴더만 고칩니다. 에이전트끼리 import하지 않습니다.
* **외부 쓰기는 `Action`(do / undo / verify)으로만** 합니다. 그래서 승인, 감사, 보상이 자동으로 붙습니다.

자세한 계약과 규칙은 [docs/architecture.md](docs/architecture.md)를 보세요.

<a id="workflow"></a>
### 워크플로우 (전세사기 탐지견)

```text
1. 감지      5분 순찰(스케줄) 또는 집에서 지역·매물 입력
2. 판단      LLM이 주소·보증금·면적 추출 → 공공데이터 조회 → 규칙으로 위험 등급 판정
3. 승인      interrupt로 멈춤 → 카카오톡 카드 → 확인 페이지에서 승인/거절
4. 실행      Google Calendar 집보기 일정 → 할 일 앱 계약 전 할 일
             (실패 시 이미 만든 것을 역순으로 삭제)
5. 확인·통지 재조회로 반영 확인 → 카카오톡 완료 알림
```

위험 판정은 **규칙 코드**가 합니다. LLM은 정보 추출과 문장 작성만 맡습니다.

| 검사 | 데이터 | 🔴 위험 | 🟡 주의 |
| --- | --- | --- | --- |
| 전세가율 | 국토부 실거래가 | 80% 이상 | 70~80% |
| 건물 용도 | 국토부 건축물대장 | 주택이 아님 (근린생활시설 등) | 오피스텔 |

> 판정은 공공데이터 기반 참고용이며 법률 판단이 아닙니다. 계약서 검토와 등기부등본 확인은 사람이 합니다.

<a id="workflow-workout"></a>
### 워크플로우 (작심삼일 햄스터)

```text
1. 감지      매일 08:30 스케줄 (방해 금지 시간이 끝난 직후)
2. 수집      등록한 운동 종목 + 지난 7일 기록 + 캘린더 일정(예약된 PT·필라테스) + 완료한 할 일
3. 추출      LLM이 캘린더 제목·메모를 등록된 종목으로 분류하고 시간 추출 → 스키마 검증
4. 판단      규칙: 마지막 운동 뒤 3일째 기록 없음 또는 주간 목표 미달 → 빈 시간과 종목 선택
             (순항 중이면 실행을 만들지 않고 SKIPPED만 기록)
5. 승인      interrupt로 멈춤 → 카카오톡 카드 "내일 19:00 러닝 30분 넣을까요?" → 승인/거절
6. 실행      Google Calendar 운동 일정 → 할 일 앱 "러닝화 챙기기"
             (할 일 생성 실패 시 일정 삭제 → 재조회)
7. 확인·통지 재조회로 반영 확인 → 카카오톡 완료 알림
```

| 규칙 | 내용 |
| --- | --- |
| 3일 경보 | 마지막 운동 기록 뒤 3일째까지 기록이 없음 |
| 주간 목표 | 종목별 또는 전체 주 N회. 남은 요일 안에 채우기 어려우면 제안 |
| 예약형 (PT·필라테스) | 캘린더에 예약이 있으면 운동한 것으로 세고 새 일정을 제안하지 않음 |
| 자율형 (러닝·헬스·복싱) | 빈 시간 30~60분을 찾아 제안 |
| 긴 운동 (등산) | 주말 반나절 빈 시간을 찾아 제안 |
| 종목 고르기 | 가장 오래 안 한 종목부터 |
| 하루 한 번 | business_key = 날짜 → 같은 날 두 번 제안하지 않음 |

LLM 출력 스키마는 `{source_id, activity: 등록 종목 | null, minutes: 1~600, date: 오늘 이전}`이고, 검증에 실패하면 2회 재시도 후 FAILED로 끝납니다. 경보와 일정 선택은 **규칙 코드**가 하고, 운동 강도·무게 추천은 하지 않습니다.

<a id="external-tools"></a>
### 외부 도구

| 구분 | 도구 | 역할 | 쓰기 | 보상 |
| --- | --- | --- | --- | --- |
| 필수 1 | 공공데이터포털 (국토부 실거래가·건축물대장) | 위험 검사 근거 | 읽기 | - |
| 필수 2 | Google Calendar | 집보기 일정 / 운동 일정 (예약된 운동 읽기 포함) | ✅ | 일정 삭제 |
| 필수 3 | 할 일 앱 (기본 Todoist, 교체 가능) | 계약 전 할 일 / 운동 준비물, 완료 체크를 운동 기록으로 읽기 | ✅ | 할 일 삭제 |
| 필수 (작심삼일 햄스터의 3번째 도구) | 카카오톡 메시지 API | 승인 요청, 완료 알림 | ✅ | 되돌릴 수 없음 → 정정 메시지 |
| 보조 | 행안부 도로명주소 API | 주소 → 법정동 코드 | 읽기 | - |

> **할 일 앱은 바꿀 수 있습니다.** 에이전트는 `adapters/todo/`의 `TodoPort`(만들기·지우기·조회·업무 키로 찾기·완료 목록)만 씁니다. 기본 구현은 Todoist이고, 팀이 만든 할 일 서비스로 바꿀 때는 같은 인터페이스를 구현한 어댑터 하나만 추가합니다 (`TODO_PROVIDER`).
> * 팀이 직접 만든 서비스는 발제 기준에서 **외부 도구 3종에 들어가지 않을 수 있습니다** (내부 DB와 같은 취급). 그 경우 3종을 다른 외부 서비스로 채워야 하니 튜터님께 먼저 확인합니다.
> * 실서비스를 참고해 새로 만드는 것은 괜찮지만, 그 서비스의 비공개 API를 분석해 호출하는 방식은 이용약관 위반과 계정 차단 위험이 있어 쓰지 않습니다. 외부 서비스는 공식 공개 API만 연결합니다.

<a id="safety"></a>
### 안전장치

* **승인 전 변경 없음:** 외부 쓰기는 항상 승인 뒤에만 합니다. 링크를 여는 것만으로는 승인되지 않고, 1회용·24시간 서명 토큰을 POST로 검증합니다.
* **중복 방어:** 업무 키로 진행 중인 실행을 막고, 쓰기 전에 같은 일정·할 일이 있는지 먼저 조회합니다.
* **timeout은 실패가 아닙니다:** 쓰기 결과가 불명확하면 조회로 확인하고, 그래도 모르면 `MANUAL_REQUIRED`로 넘깁니다.
* **보상:** 부분 성공 후 실패하면 완료된 작업을 역순으로 되돌리고 다시 조회합니다. 보상도 실패하면 남은 상태와 복구 절차를 runbook에 남깁니다.
* **카톡 방해 금지:** 23:00~08:00에 끝난 검사는 08:00에 모아서 보냅니다.
* **감사로그:** 실행별 JSONL에 상태 전이, 외부 호출, 승인자, 오류, 보상을 추가만 합니다. 주소는 동 단위까지만 남깁니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- GETTING STARTED -->
<a id="getting-started"></a>
## 시작하기

<a id="prerequisites"></a>
### 사전 준비

* Python 3.12 이상
* Node.js 20 이상
* 발급받을 키
  * [공공데이터포털](https://www.data.go.kr) serviceKey: 아파트·연립다세대 매매·전월세 실거래가, 건축HUB 건축물대장
  * [도로명주소 API](https://business.juso.go.kr) 승인키
  * Google Calendar 서비스 계정 (테스트 캘린더를 서비스 계정에 공유)
  * 할 일 앱 API 토큰 (기본 Todoist. 팀 자체 할 일 서비스로 바꾸면 그 서비스의 키)
  * [Kakao Developers](https://developers.kakao.com) 앱 (카카오 로그인, `talk_message` 동의)
  * 사용할 LLM API 키

> 모든 외부 변경은 테스트 계정과 테스트 캘린더에서만 합니다.

<a id="installation"></a>
### 설치

1. 레포를 클론합니다.
   ```sh
   git clone https://github.com/mjlee0914/my-home.git
   cd my-home
   ```
2. 백엔드 의존성을 설치합니다.
   ```sh
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. 환경 변수를 채웁니다. `.env`는 커밋하지 않습니다.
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
   TODO_API_BASE=                    # 자체 할 일 서비스를 쓸 때만
   KAKAO_REST_API_KEY=your-rest-api-key
   KAKAO_REFRESH_TOKEN=your-refresh-token
   APPROVAL_BASE_URL=https://your-fixed-domain.ngrok-free.app
   APPROVAL_LINK_SECRET=change-me
   LLM_API_KEY=your-llm-key
   ```
4. 프론트 의존성을 설치합니다.
   ```sh
   cd web
   npm install
   ```

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- USAGE -->
<a id="usage"></a>
## 사용법

1. 백엔드와 스케줄러를 실행합니다.
   ```sh
   uvicorn platform.api:app --reload
   ```
2. 3D 집을 실행합니다.
   ```sh
   cd web && npm run dev
   ```
3. 브라우저에서 집을 열고 물건을 누릅니다.

   | 메인 | 탐지견 | 펭귄 냉장고 | 작심삼일 햄스터 |
   | --- | --- | --- | --- |
   | ![메인](images/main.png) | ![탐지견](images/dog.png) | ![냉장고](images/fridge.png) | ![작심삼일 햄스터](images/workout.png) |

4. 탐지견에 지역을 입력하면 위험 단지가 나오고, "보러 가기"를 고르면 카카오톡으로 승인 요청이 옵니다. 카톡 버튼 → 확인 페이지에서 승인하면 캘린더와 할 일 앱에 반영됩니다.
5. 햄스터에 하는 운동을 등록해 두면, 매일 아침 3일 공백이나 주간 목표를 확인해 같은 방식으로 운동 일정을 제안합니다.

> 승인 페이지를 휴대폰에서 열려면 승인 페이지만 고정 도메인(ngrok 등)으로 공개하고, 그 도메인을 Kakao Developers에 등록해야 합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- TESTING -->
<a id="testing"></a>
## 시험 시나리오

```sh
pytest tests/platform tests/agents
pytest tests/scenarios   # T1~T8
```

| ID | 시험 | 기대 결과 |
| --- | --- | --- |
| T1 | 정상 → 승인 | SUCCEEDED, 일정·할 일 생성 후 재조회 |
| T2 | 정상 → 거절 | REJECTED, 외부 변경 없음 |
| T3 | 잘못된 입력 / 깨진 LLM 출력 | 재시도 2회 후 FAILED, 쓰기 없음 |
| T4 | 같은 이벤트 재수신 | 새 실행 없음, 중복 없음 |
| T5 | 같은 승인 재전송 / 권한 없는 승인 | 둘 다 거부 |
| T6 | 외부 API 오류·timeout | 제한된 재시도, 쓰기는 조회 후 판단 |
| T7 | 일정 생성 후 할 일 생성 실패 | 일정 삭제 후 재조회, COMPENSATED |
| T8 | 일정 삭제도 실패 | MANUAL_REQUIRED, runbook 기록 |

결과와 실제 호출 / 오류 주입 구분은 `tests/scenarios/RESULTS.md`에 기록합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- ROADMAP -->
<a id="roadmap"></a>
## 로드맵

- [x] 주제·컨셉 확정 (우리 집 + 개인 에이전트)
- [x] 3D 집 프로토타입
- [x] 아키텍처·에이전트 계약 초안
- [ ] 공통 플랫폼
    - [ ] 에이전트 계약, FakeAgent
    - [ ] 승인 (카톡 카드 → 확인 페이지 → 재개)
    - [ ] 감사로그, outbox, 보상 실행기, 스케줄러
- [ ] 전세사기 탐지견 + T1~T8
- [ ] 냉장고 지킴이
- [ ] 작심삼일 햄스터 (운동 등록, 3일 경보, 일정 제안)
- [ ] 할 일 어댑터 확정 (Todoist / 팀 자체 할 일 서비스)
- [ ] 3D 모델 교체 (GLB)
- [ ] 선택: 영속 Checkpointer로 재시작 후 복구

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- PROJECT STRUCTURE -->
<a id="project-structure"></a>
## 폴더 구조

```text
├── platform/      # 집: 계약, 실행기, 승인, outbox, 감사, 보상, 스케줄러, API
├── agents/        # 가구: dog/, fridge/, workout/
├── adapters/      # 외부 도구: 공공데이터, Calendar, todo/(Todoist·자체 서비스), 카카오톡
├── web/           # 3D 우리 집 (가구별 Model.jsx + Panel.jsx)
├── tests/         # platform/, agents/, scenarios/
├── docs/          # problem.md, architecture.md, runbook.md
├── logs/          # 감사로그 (커밋 제외)
└── images/        # README 스크린샷
```

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- CONTRIBUTING -->
<a id="contributing"></a>
## 기여 방법

1. 이슈를 만들거나 담당 이슈를 고릅니다.
2. 브랜치를 만듭니다 (`git checkout -b feat/dog-risk-rules`).
3. 커밋합니다 (`git commit -m "feat(dog): 전세가율 규칙 추가"`).
4. 푸시합니다 (`git push origin feat/dog-risk-rules`).
5. PR을 열고 **다른 팀원 한 명 이상**에게 리뷰를 받습니다.

* 에이전트 코드는 자기 `agents/{name}/` 폴더 안에서만 고칩니다.
* `platform/`을 고치는 PR은 FakeAgent 테스트가 통과해야 합니다.
* 키, 토큰, `.env`, 실제 개인정보는 커밋하지 않습니다.
* 개인별 코드·PR·시험·리뷰 기록은 `contributions.md`에 남깁니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- TEAM -->
<a id="team"></a>
## 팀

| 이름 | 에이전트 | 플랫폼 담당 |
| --- | --- | --- |
| 이명지 | 작심삼일 햄스터 | (확정 예정) |
| 원정린 | 냉장고 지킴이 펭귄 | (확정 예정) |
| 이승주 | 전세사기 탐지견 | (확정 예정) |

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- LICENSE -->
<a id="license"></a>
## 라이선스

라이선스는 팀에서 확정 후 `LICENSE` 파일로 추가합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- ACKNOWLEDGMENTS -->
<a id="acknowledgments"></a>
## 참고 및 감사

* [HOUSE-SAFE-PRJ](https://github.com/Jyundev/HOUSE-SAFE-PRJ): 전세사기 검사 항목 기획과 데이터 출처를 참고했습니다. 코드는 가져오지 않았습니다.
* [공공데이터포털](https://www.data.go.kr): 국토교통부 실거래가·건축물대장, 식약처 식품영양성분 데이터
* [React Three Fiber](https://github.com/pmndrs/react-three-fiber), [drei](https://github.com/pmndrs/drei)
* [Best-README-Template](https://github.com/othneildrew/Best-README-Template)
* [Shields.io](https://shields.io)

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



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
