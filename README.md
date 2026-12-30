<a id="readme-top"></a>

<p align="right"><strong>한국어</strong> | <a href="README.en.md">English</a></p>

<div align="center">
  <a href="https://github.com/eeseuju/my-home">
    <img src="images/logo.png" alt="글로비 하우스 스노우글로브" width="220">
  </a>

  <h1>글로비 하우스</h1>

  <p>
    <strong>내 하루를 챙겨 주는 작은 친구들, 글로비(Globee)</strong>
    <br />
    스노우글로브 안의 글로비에게 생활 속 반복되는 일을 맡기는 개인 라이프스타일 매니저입니다.
    <br />
    일은 글로비가 준비하고, 정하는 것은 언제나 사람입니다.
  </p>

[![Contributors][contributors-shield]][contributors-url]
[![Issues][issues-shield]][issues-url]
[![Python][Python-badge]][Python-url]
[![LangGraph][LangGraph-badge]][LangGraph-url]
[![FastAPI][FastAPI-badge]][FastAPI-url]
[![PostgreSQL][Postgres-badge]][Postgres-url]

  <p>
    <a href="#demo">시연 보기</a>
    &middot;
    <a href="#agents">글로비 소개</a>
    &middot;
    <a href="#getting-started">시작하기</a>
    &middot;
    <a href="docs/architecture.md">아키텍처 문서</a>
  </p>
</div>

<a id="demo"></a>

<div align="center">
  <img src="images/demo.gif" alt="글로비 하우스 시연: 글로비를 켜고, 제안을 허락하면 캘린더와 디스코드에 남고, 실패하면 되돌리는 모습" width="100%">
  <br />
  <sub>글로비 하우스 웹 화면 시연입니다. 예시 데이터로 움직입니다. 캘린더·투두이스트·디스코드 창 가운데 "실제 화면" 표시가 있는 것은 실제 앱을 캡처한 것이고, 나머지는 따라 만든 것입니다.</sub>
</div>

<br />

<details>
  <summary>목차</summary>
  <ol>
    <li><a href="#demo">시연</a></li>
    <li>
      <a href="#about-the-project">프로젝트 소개</a>
      <ul>
        <li><a href="#agents">글로비(에이전트)</a></li>
        <li><a href="#house">글로비 하우스 화면</a></li>
        <li><a href="#approval">먼저 묻고, 실패하면 되돌리기</a></li>
        <li><a href="#current-status">진행 상황</a></li>
        <li><a href="#built-with">사용 기술</a></li>
      </ul>
    </li>
    <li>
      <a href="#how-it-works">동작 방식</a>
      <ul>
        <li><a href="#architecture">구조</a></li>
        <li><a href="#workflow">공통 흐름</a></li>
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
    <li><a href="#testing">테스트와 시험 시나리오</a></li>
    <li><a href="#roadmap">로드맵</a></li>
    <li><a href="#project-structure">폴더 구조</a></li>
    <li><a href="#contributing">기여 방법</a></li>
    <li><a href="#team">팀</a></li>
    <li><a href="#acknowledgments">참고 및 감사</a></li>
    <li><a href="#copyright">저작권</a></li>
  </ol>
</details>



<!-- ABOUT THE PROJECT -->
<a id="about-the-project"></a>
## 프로젝트 소개

생활 속 반복 업무는 여러 앱에 흩어져 있습니다. 전세 매물 하나를 확인하려면 실거래가 사이트, 메모장, 캘린더를 오가야 하고, 냉장고 속 유통기한은 기억에만 의존하고, 새로 시작한 운동은 사흘을 넘기기 어렵습니다.

**글로비 하우스**는 이런 일을 스노우글로브 안의 요정, 글로비에게 맡깁니다. 집, 회사처럼 생활 공간마다 글로브를 하나 두고, 그 안에 필요한 에이전트를 설치합니다.

| 화면의 말 | 코드 이름 | 뜻 |
| --- | --- | --- |
| 스노우글로브 | `Workspace` | 집, 회사 같은 공간 |
| 에이전트 종류 | `Agent` | 계약을 구현한 코드. 한 번만 만든다 |
| 글로브 안의 글로비(요정) | `AgentInstallation` | 특정 글로브에 설치된 에이전트와 그 설정 |

* **각자 실제로 쓸 에이전트:** 팀원마다 자기 생활에 필요한 에이전트를 만듭니다.
* **플랫폼이 공통 기능을 책임집니다:** 승인, 알림, 감사로그, 실패 시 되돌리기는 `core`가 제공하고, 에이전트는 정해진 계약만 지키면 붙습니다.
* **멈출 때를 압니다:** 외부 변경 전에는 멈추고, 중간에 실패하면 이미 바꾼 것을 되돌리며, 되돌릴 수 없으면 사람에게 넘깁니다.
* **개인용입니다:** 글로브 하나는 한 사람만 씁니다. 초대 코드를 받은 친구는 놀러 와서 방을 구경하고 방명록을 남길 수 있지만, 내 기록은 보지 못합니다.
* **연결이 없어도 씁니다:** Google Calendar나 Todoist를 연결하지 않아도 일정과 할 일을 앱 안에 저장합니다(`.env`의 값을 쓰는 서버 주인은 제외).

<a id="agents"></a>
### 글로비(에이전트)

필요한 글로비만 켜서 씁니다. 구성은 사람마다 다릅니다.

<table>
  <tr>
    <td align="center" width="25%">
      <img src="images/globies/calendar.webp" alt="캘린더 글로비" height="180"><br />
      <strong>캘린더 글로비</strong> <code>calendar</code><br />
      <sub>날짜가 있는 약속을 일정에 넣고, 겹치면 알려 줍니다</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/workout.webp" alt="핏 글로비" height="180"><br />
      <strong>핏 글로비</strong> <code>workout</code><br />
      <sub>기록을 보고 필요할 때만 운동을 제안합니다</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/fridge.webp" alt="냉장고 글로비" height="180"><br />
      <strong>냉장고 글로비</strong> <code>fridge</code><br />
      <sub>산 재료를 기억하고, 있는 재료로 저녁을 골라 줍니다</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/organizer.webp" alt="나들이 글로비" height="180"><br />
      <strong>나들이 글로비</strong> <code>organizer</code><br />
      <sub>다가오는 약속을 보고 갈 곳과 선물을 추천합니다</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="25%">
      <img src="images/globies/forge.webp" alt="다이어리 글로비" height="180"><br />
      <strong>다이어리 글로비</strong> <code>forge</code><br />
      <sub>일기 속 핑계를 10분짜리 할 일로 바꿔 줍니다</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/dog.webp" alt="탐정 글로비" height="180"><br />
      <strong>탐정 글로비</strong> <code>dog</code><br />
      <sub>전세 매물 글을 읽고 전세사기 위험 신호를 찾습니다</sub>
    </td>
    <td align="center" width="25%">
      <img src="images/globies/translator.webp" alt="번역 글로비" height="180"><br />
      <strong>번역 글로비</strong> <code>translator</code><br />
      <sub>메일로 온 영상과 음성을 한국어와 영어 자막으로 만듭니다</sub>
    </td>
  </tr>
</table>

| 에이전트 | 코드 이름 | 담당 | 실행 시점 | 외부 도구 |
| --- | --- | --- | --- | --- |
| 캘린더 요정 | `calendar` | 원정린 | 요청 즉시(남은 것은 5분 스케줄) | Google Calendar, Discord |
| [운동 에이전트](src/globee/agents/workout/README.md) | `workout` | 이명지 | 매일 06:30, 직접 요청 | Open-Meteo(읽기), Google Calendar, Discord |
| 냉장고지킴이 | `fridge` | 원정린 | 재료를 적을 때, 저녁 메뉴 제안(18:00쯤) | Google Sheets·식품안전나라 레시피(읽기), Discord |
| 모임코스매니저 | `organizer` | 원정린 | 매일 09:00, 직접 요청 | Google Calendar·Google Sheets·서울 음식관광 DB·웹 검색(읽기) |
| 멘탈리티제련소 | `forge` | 이승주 | 글을 낼 때 | Google Calendar(빈 시간 읽기), Todoist, Discord |
| 전세사기탐지 | `dog` | 이승주 | 매물 접수 즉시(남은 것은 5분 스케줄) | 공공데이터(읽기), Google Calendar, Discord |
| 번역 요정 | `translator` | 원정린 | 5분마다 새 메일 확인(노트북의 별도 프로그램) | Gmail·Google Drive·Dropbox·네이버 대용량 첨부(읽기) |

나들이 글로비는 캘린더를 직접 바꾸지 않습니다. 정해진 계획을 캘린더 글로비에게 맡기고, 승인도 거기서 받습니다. 선물은 정할 때까지 도와줍니다. 다른 선물을 다시 추천받거나, 종류와 예산을 다시 적거나, 다음 날 다시 묻게 할 수 있습니다.

번역 글로비는 밖에 아무것도 쓰지 않아서 승인 카드가 없습니다. 대신 디스코드 질문 카드로 시작할지, 두 말이 섞였으면 어느 말로 옮길지 묻습니다. 자막은 쓰는 사람의 노트북에만 저장하고, 검수와 납품은 사람이 합니다.

<a id="house"></a>
### 글로비 하우스 화면

지붕이 열린 3D 오두막이 스노우글로브 안에 들어 있고, 켜 둔 글로비가 그 방에서 지냅니다.

<table>
  <tr>
    <td width="50%"><img src="images/house-room.webp" alt="새해 방: 스노우글로브 속 3D 방 한가운데 둥근 상에 글로비들이 둘러앉아 떡국을 먹는 모습"></td>
    <td width="50%"><img src="images/house-visit.webp" alt="초대 코드로 친구의 글로브에 놀러 가 방명록을 남기는 화면"></td>
  </tr>
  <tr>
    <td valign="top"><strong>함께 지내는 방.</strong> 글로비를 누르면 오른쪽에 그 글로비의 카드가 열립니다. 방과 창밖은 시간과 날씨를 따라 바뀝니다.</td>
    <td valign="top"><strong>놀러 가기.</strong> 초대 코드로 친구의 방에 가서 켜 둔 글로비를 만나고 방명록을 남깁니다.</td>
  </tr>
</table>

* **3D 소품:** 토끼, 폴라로이드, 추억 물건은 눌러 볼 수 있습니다. 추억 물건은 글로비와 일을 함께할수록 늘어납니다.
* **기념일 방:** 날짜가 되면 방이 저절로 바뀌고, 미리 볼 수도 있습니다. 새해에는 글로비들이 둥근 상에 둘러앉아 떡국을 먹고, 상을 누르면 일어나 절합니다(위 그림). 크리스마스에는 벽난로 옆에 큰 트리가, 생일에는 방 한가운데에 큰 케이크가 놓입니다.
* **친밀도와 풍경:** 일을 끝내면 간식이 생깁니다. 간식을 주어 친해지면 글로브에 오로라가 뜹니다.
* **쉬운 시작:** 핏 글로비 카드는 큰 버튼 두 개로 시작합니다. 글로비마다 필요한 버튼이 있어 명령어를 외우지 않아도 됩니다.
* **내 글로브:** 받침대에 내 아이디를 새기고, 외부 앱을 연결하거나 끊고, 글로비별로 모은 자료를 지웁니다.

> 화면 코드는 아직 이 레포에 없습니다. 화면이 부르는 API는 `dev`에 있습니다 ([API 서버와 Discord 봇](#api)).

<a id="approval"></a>
### 먼저 묻고, 실패하면 되돌리기

<table>
  <tr>
    <td width="50%"><img src="images/step-ask.webp" alt="핏 글로비가 상체 운동 60분을 제안하고 캘린더에 추가, 오늘은 가볍게, 오늘은 패스 중에서 고르게 하는 화면"></td>
    <td width="50%"><img src="images/step-done.webp" alt="캘린더 글로비가 허락을 받은 뒤 구글 캘린더 일정과 디스코드 카드를 남긴 화면"></td>
  </tr>
  <tr>
    <td valign="top"><strong>1. 먼저 물어봅니다.</strong> 무엇을 만들지 보여 주고 기다립니다. 거절하면 아무것도 바뀌지 않습니다.</td>
    <td valign="top"><strong>2. 허락하면 남깁니다.</strong> 그때 캘린더, 투두이스트, 디스코드에 쓰고 다시 조회해 확인합니다.</td>
  </tr>
  <tr>
    <td width="50%"><img src="images/step-undo.webp" alt="디스코드가 실패하자 먼저 만든 할 일을 거꾸로 지운 화면"></td>
    <td width="50%"><img src="images/step-warn.webp" alt="탐정 글로비가 매물의 전세가율과 위험한 이유를 보여 주는 화면"></td>
  </tr>
  <tr>
    <td valign="top"><strong>3. 실패하면 되돌립니다.</strong> 하나가 거절되면 먼저 만든 것도 거꾸로 지웁니다. 지우지 못하면 사람에게 넘깁니다.</td>
    <td valign="top"><strong>4. 이유를 함께 보여 줍니다.</strong> 위험하다고 판단하면 근거를 적습니다. 갈지 말지는 사람이 정합니다.</td>
  </tr>
</table>

<a id="current-status"></a>
### 진행 상황

| 항목 | 상태 |
| --- | --- |
| 아키텍처·에이전트 계약 설계 | ✅ [docs/architecture.md](docs/architecture.md) |
| core: 계약, 상태 전이, 오류 종류 | ✅ 완료 |
| core: 최소 실행기 (접수, 업무 키 중복 방지, 승인 대기·재개, 실행 후 재조회) | ✅ 완료 |
| Neon 공통 테이블과 migrate, SQLAlchemy 2.0 모델 | ✅ 완료 |
| core: 웹용 API (글로브 목록, 접수, 실행 목록, 승인 카드, 승인 결정) | ✅ 완료 (Keycloak·Supabase 설정이 없으면 시험용 토큰 1개로 로그인, 글로브 주인이 아니면 403) |
| Google Calendar 어댑터 | ✅ 완료 |
| CI (Ruff, import 방향 검사, pytest·커버리지, Gitleaks) | ✅ 완료 |
| 캘린더 요정, 모임코스매니저, 냉장고지킴이 | ✅ 구현. 자동 시험은 가짜 외부 서비스 |
| 운동 에이전트 (기록 → 빠진 부위와 빈 시간으로 제안 → 승인 → 캘린더 일정과 루틴 카드) | ✅ 기본 제안 구현. 시험용 캘린더·Discord에서 승인까지 확인 ([#108](https://github.com/eeseuju/my-home/issues/108)) |
| 전세사기탐지 (매물 글 읽기 → 실거래가로 전세가율 판정 → 승인 → 확인 목록이 적힌 캘린더 일정과 Discord 카드) | ✅ 구현. 자동 시험은 가짜 외부 서비스 |
| 멘탈리티제련소 (글 정리 → 할 일 고지서 → 승인 → 10분씩 마감을 적은 Todoist 할 일, Discord) | ✅ 구현. 자동 시험은 가짜 외부 서비스 |
| 번역 요정 (의뢰 메일 찾기 → 시작 묻기 → 받아쓰기 → 번역 → 다듬기 → 원문과 번역 자막) | ✅ 첫 버전 구현 ([#137](https://github.com/eeseuju/my-home/pull/137), [#141](https://github.com/eeseuju/my-home/pull/141)). 1분 안팎의 영어 영상으로 확인. 한국어 영상, 여러 명이 말하는 영상, 긴 영상은 확인 전 |
| Discord 봇 (질문, 승인 버튼, 명령어) | ✅ 구현 |
| core: 자동 되돌리기 (중간에 거절되면 역순으로), 멈춘 실행 정리 함수 | ✅ 완료 |
| core: 스케줄러 (정기 실행, 승인 자동 만료, 멈춘 실행 정리) | ✅ 완료 (API 서버가 켜져 있을 때 동작) |
| core: 로그인 토큰 검사 (Keycloak, Supabase) | ✅ 완료 (`KEYCLOAK_ISSUER` 또는 `SUPABASE_URL`이 있을 때 동작) |
| core: 외부 앱 연결 (Google Calendar, Todoist, Discord 웹훅) | ✅ API 완료. 값은 암호화해 저장. 실제 Google·Todoist 계정으로는 확인 전 ([#145](https://github.com/eeseuju/my-home/pull/145)) |
| core: 연결 없이 쓰기 (일정과 할 일을 앱 DB에 저장) | ✅ 완료 ([#146](https://github.com/eeseuju/my-home/pull/146)) |
| core: 초대 코드, 방문 수, 방명록 | ✅ API 완료 ([#146](https://github.com/eeseuju/my-home/pull/146)) |
| core: 글로비별 내 자료 지우기, 매물 원문 암호화 | ✅ 완료 ([#143](https://github.com/eeseuju/my-home/pull/143)) |
| core: 관리자 API (실패한 실행, 설정과 바뀐 이력) | ✅ 완료 ([#140](https://github.com/eeseuju/my-home/pull/140)) |
| 서버 배포 스크립트 (Ubuntu, Caddy, systemd) | ✅ 추가 ([#147](https://github.com/eeseuju/my-home/pull/147)) |
| adapters: LLM 사용 기록 (Phoenix) | ✅ 완료 (`PHOENIX_COLLECTOR_ENDPOINT`가 있을 때 동작) |
| core: 알림(outbox → Discord, 방해 금지, 3번까지 재시도) | ✅ 완료 (API 서버가 켜져 있을 때 동작) |
| 웹 (글로비 하우스: 3D 방, 승인 카드, 대시보드, 놀러 가기) | 🚧 화면과 예시 데이터 시연 완성. `dev`에 합치기 전. 운동 기록 화면(`/workout`)은 `dev`에 있음 |
| T1~T8 시나리오 시험 | 🚧 전세사기탐지, 멘탈리티제련소, 캘린더 요정 흐름은 자동 시험 (외부 서비스는 가짜). 실제 서비스 결과는 [시험 계획](docs/test-plan.md)에 채우는 중 |

<a id="built-with"></a>
### 사용 기술

* [![Python][Python-badge]][Python-url] 3.13, [uv](https://docs.astral.sh/uv/)
* [![LangGraph][LangGraph-badge]][LangGraph-url]
* [![FastAPI][FastAPI-badge]][FastAPI-url]
* [![PostgreSQL][Postgres-badge]][Postgres-url] [Neon](https://neon.tech), [SQLAlchemy 2.0](https://docs.sqlalchemy.org/) (드라이버: psycopg)
* [Pydantic](https://docs.pydantic.dev/): 설정과 LLM 출력 검증
* [Keycloak](https://www.keycloak.org/) (로그인), [Phoenix](https://phoenix.arize.com/) (LLM 사용 기록), [discord.py](https://discordpy.readthedocs.io/) (봇)
* [![Three.js][Three-badge]][Three-url] 글로비 하우스 3D 웹 화면 (`dev`에 합치기 전)

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- HOW IT WORKS -->
<a id="how-it-works"></a>
## 동작 방식

<a id="architecture"></a>
### 구조

```mermaid
flowchart LR
  U["사용자"] --> WEB["web/<br/>3D 글로브, 승인함"]
  WEB --> API["core/api"]
  subgraph Platform["core/"]
    API --> RUN["runner 실행·재개"]
    SCH["scheduler"] --> RUN
    APR["approvals 승인"]
    CMP["compensation 되돌리기"]
    OUT["outbox 알림"]
    AUD["audit 감사로그"]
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
  Agents -->|ctx로만 접근| APR & CMP & OUT & AUD
  CMP --> ADP["adapters/ 외부 도구"]
  OUT --> ADP
  Platform --> DB[("Neon")]
```

* **`core/`**: 실행, 승인, 알림, 감사로그, 되돌리기, 스케줄러를 제공합니다. 특정 에이전트 이름을 모르고, 등록된 목록만 돕니다.
* **`agents/{name}/`**: 각자 자기 폴더만 고칩니다. 에이전트끼리 import하지 않습니다 (CI의 `lint-imports`가 검사).
* **`adapters/`**: 외부 도구 연결을 함께 씁니다. 캘린더·할 일 앱·메신저는 인터페이스(port) 뒤에 두어 바꿀 수 있게 합니다.
* **외부 쓰기는 `Action`(do / undo / verify / find_existing)으로만** 합니다. 그래서 승인, 감사, 되돌리기가 자동으로 붙습니다.
* **중요한 분기는 규칙 코드가** 정합니다. LLM은 추출과 문장 정리만 맡습니다.

자세한 계약, 상태 전이, 테이블은 [docs/architecture.md](docs/architecture.md)를 보세요.

<a id="workflow"></a>
### 공통 흐름

번역 요정을 뺀 모든 에이전트는 같은 순서로 일합니다. 번역 요정은 밖에 쓰지 않고 오래 걸려서 별도 프로그램이 맡습니다 ([번역 요정](#translator)).

```text
1. 시작      스케줄 또는 사용자 입력. 이미 처리한 업무 키면 새 실행을 만들지 않음
2. 수집      에이전트가 필요한 정보를 모음
3. 구조화    LLM이 글을 구조화하고 스키마로 검증 (실패하면 재시도 후 FAILED)
4. 판단      규칙 코드가 할 일이 있는지 결정 (없으면 SKIPPED)
5. 승인      실행을 멈추고 승인 카드 표시 → 승인 / 거절 / 24시간 무응답이면 만료
6. 실행      승인되면 Action을 순서대로 실행하고, 끝나면 전부 다시 조회해 확인
7. 복구      중간에 실패하면 만든 것을 역순으로 되돌림. 되돌릴 수 없거나 결과를 모르면 MANUAL_REQUIRED
```

<a id="external-tools"></a>
### 외부 도구

| 에이전트 | 읽기 | 쓰기 (승인 후, 되돌리기 가능) |
| --- | --- | --- |
| 전세사기탐지 | 공공데이터포털 (국토부 실거래가 등) | Google Calendar 집보기 일정(확인 목록 포함), Discord 집보기 확인 카드 |
| 운동 에이전트 | Open-Meteo 날씨 | Google Calendar 운동 일정, 메신저 루틴 카드 |
| 냉장고지킴이 | Google Sheets와 식품안전나라 레시피 | Discord 레시피 카드 |
| 캘린더 요정 | Google Calendar 겹치는 일정 | Google Calendar 일정, Discord 계획 카드 |
| 모임코스매니저 | Google Calendar, Google Sheets, 서울 음식관광 DB, 웹 검색 | 없음 (캘린더 요정에게 맡김) |
| 멘탈리티제련소 | Google Calendar 빈 시간 | Todoist 할 일(10분씩 마감), Discord 고지서 |
| 번역 요정 | Gmail, Google Drive, Dropbox, 네이버 대용량 첨부 | 없음 (노트북 폴더에 자막 저장) |

* **알림과 업무 메시지는 다릅니다.** Discord 웹훅으로 보내는 승인 요청·결과 알림은 되돌리지 않고 외부 도구 수에 넣지 않습니다. 운동 에이전트의 루틴 카드처럼 승인 후 게시하는 업무 결과는 `Action`이고 되돌리기 대상입니다.
* **연결은 글로브마다 다릅니다.** 연결한 값이 있으면 그것을 쓰고, 없으면 서버 주인만 `.env`의 값을 씁니다. 주인이 아닌데 연결이 없으면 일정과 제련소 할 일은 앱 DB에 저장하고, Discord 단계는 건너뜁니다.
* **캘린더는 서비스 계정 하나를 함께 씁니다.** 서비스 계정 이메일을 각자의 캘린더에 초대합니다. 주인의 캘린더 ID는 `.env`에만 두고, 화면에서 연결한 값은 암호화해 저장합니다. 같은 캘린더에서는 제목 앞에 `[전세]`, `[운동]`처럼 표시합니다.
* 외부 서비스는 공식 공개 API만 연결합니다.

<a id="safety"></a>
### 안전장치

아래는 `core`가 보장할 공통 정책입니다. 일부는 아직 구현 전입니다 ([진행 상황](#current-status) 참고).

* **승인 전 변경 없음:** 외부 쓰기는 항상 승인 뒤에만 합니다. 웹에서 로그인한 글로브 주인만 승인할 수 있고, 링크를 여는 것만으로는 승인되지 않습니다. 어떤 설정으로도 끌 수 없습니다.
* **중복 방어:** `(설치, 업무 키, 시도 횟수)`가 같은 실행은 하나만 만들어지고, 이미 결정된 승인은 다시 처리하지 않습니다 (409).
* **timeout은 실패가 아닙니다:** 쓰기 결과가 불명확하면 `find_existing`으로 조회하고, 그래도 모르면 `MANUAL_REQUIRED`로 넘깁니다.
* **되돌리기:** 일부만 성공하고 실패하면 만든 순서의 역순으로 `undo` → `verify`합니다. 하나라도 남으면 남은 외부 ID와 함께 사람에게 넘깁니다.
* **방해 금지:** 23:00~08:00에 생긴 알림은 08:00에 모아서 보냅니다.
* **감사로그:** 추가만 하고 고치지 않습니다. 비밀값, 주소 원문, 사용자가 쓴 글은 남기지 않습니다.
* **내 자료:** 매물 원문과 제련소 글은 암호화해 저장하고 기한이 지나면 지웁니다. 글로브 주인은 글로비별로 모은 자료를 한 번에 지울 수 있습니다. 실행·승인 기록과 이미 만든 일정, 할 일, Discord 글은 남습니다.
* **LLM:** 실행 1건당 최대 3회 호출하고(번역 요정은 글을 나눈 묶음마다 번역, 다듬기, 확인에 최대 8번, 번마다 최대 3회 시도), 출력은 스키마로 검증합니다. 외부 글과 LLM 출력은 믿지 않고 허용된 도구와 대상만 실행합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- GETTING STARTED -->
<a id="getting-started"></a>
## 시작하기

<a id="prerequisites"></a>
### 사전 준비

* Python 3.13
* [uv](https://docs.astral.sh/uv/getting-started/installation/)
* Postgres 데이터베이스: [Neon](https://neon.tech) 프로젝트 하나 (또는 로컬 Postgres 18)
* Google Cloud 서비스 계정 키 파일과 **시험용** 캘린더 (서비스 계정 이메일을 캘린더에 초대)
* 에이전트에 따라 필요한 키: LLM API 키, 공공데이터포털 serviceKey, Todoist 토큰, Discord 봇 토큰(봇을 안 쓰면 웹훅 주소)

> 모든 외부 변경은 시험용 계정과 시험용 캘린더에서만 합니다. 키 파일은 팀원끼리 주고받지 않고 각자 만듭니다.

<a id="installation"></a>
### 설치

1. 레포를 클론합니다.
   ```sh
   git clone https://github.com/eeseuju/my-home.git
   cd my-home
   ```
2. 의존성을 설치합니다.
   ```sh
   uv sync
   ```
3. 환경 변수를 채웁니다. `.env`는 커밋하지 않습니다. 전체 목록은 [.env.example](.env.example)에 있습니다.
   ```sh
   cp .env.example .env
   ```
   API 서버를 켜기만 할 때는 `DATABASE_URL`, `API_TEST_TOKEN`이 있으면 됩니다. 전세사기탐지를 데모나 서버에서 끝까지 돌리려면 아래 값을 모두 진짜 값으로 바꿔야 합니다. 빠지면 그 실행이 실패할 수 있습니다.
   ```env
   DATABASE_URL=your-neon-url
   GOOGLE_SERVICE_ACCOUNT_FILE=./secrets/sa.json
   GOOGLE_CALENDAR_ID=xxxx@group.calendar.google.com
   API_TEST_TOKEN=your-test-token   # API 서버를 Keycloak·Supabase 없이 켤 때만. 32자 이상
   LLM_API_KEY=your-llm-key
   LLM_MODEL=gpt-6-luna
   DATA_GO_KR_SERVICE_KEY=your-decoded-key
   JUSO_CONFM_KEY=your-juso-key
   DOG_ENCRYPTION_KEY=your-fernet-key   # 없으면 매물을 받지 않습니다. 만드는 법은 .env.example
   DISCORD_WEBHOOK_DOG=your-webhook-url   # 집보기 확인 카드. 봇을 쓰면 봇 토큰과 채널 번호로 대신합니다
   ```
   `DATABASE_URL`은 `postgresql://사용자:비밀번호@호스트:5432/DB이름` 모양입니다. 서비스 계정 키 파일은 `secrets/` 폴더를 만들어 `sa.json`으로 둡니다(git에 올라가지 않습니다).

   `API_TEST_TOKEN`은 아래 명령으로 만듭니다.
   ```sh
   uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
4. 테이블을 만듭니다. `core`의 테이블을 먼저 만들고, 그다음 에이전트별 테이블을 만듭니다.
   ```sh
   uv run --env-file .env python -m globee.core.db
   ```
   승인 대기에서 멈춘 지점을 저장하는 테이블(LangGraph Checkpointer)도 이때 만듭니다. 전에 만든 DB라면 서버를 켜기 전에 한 번 더 실행합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- USAGE -->
<a id="usage"></a>
## 사용법

처음이면 아래 두 가지로 시작합니다. 각각의 자세한 설명은 제목을 누르면 펼쳐집니다.

```sh
uv run --env-file .env uvicorn globee.main:app   # API 서버. http://localhost:8000/docs
uv run --env-file .env python -m globee.bot      # Discord 봇 (질문과 승인 버튼)
```

> 진짜 DB, 캘린더, Todoist, Discord를 쓰니 시험용 계정으로만 켭니다.

<details>
<summary><strong>터미널 데모 (전세사기탐지)</strong></summary>

전세사기탐지의 접수부터 승인까지 터미널에서 해 볼 수 있습니다. **진짜 DB, 캘린더, Discord를 쓰니** 시험용 캘린더와 채널로만 돌립니다.

```sh
uv run --env-file .env python -m globee.demo "매물 글"
```

1. 글을 접수하고 실행을 만듭니다. LLM이 주소와 보증금을 읽습니다(`.env`에 `LLM_API_KEY`, `LLM_MODEL` 필요). 월세 글이면 `SKIPPED`로 끝납니다. 보증금, 번지, 집 종류, 전용면적이 모자라면 터미널에서 하나씩 묻고("모르겠어요" 가능), 답을 넣어 다시 검사합니다. 이 변경 뒤에는 `uv run --env-file .env python -m globee.core.db`로 테이블을 먼저 만듭니다. 주소에 번지가 있으면 실거래가로 전세가율을 추정하고(`.env`에 `DATA_GO_KR_SERVICE_KEY`, `JUSO_CONFM_KEY` 필요, 처음 조회하는 구는 1분쯤 걸림), 근거가 부족하면 ⚪로 둡니다. 건축물대장 표제부로 건물 용도도 확인합니다. 주택이 아니면 🔴, 다른 용도가 섞였거나 업무시설(오피스텔)이면 🟡이고, 용도를 모르면 🟢 대신 🟡로 보여 줍니다. 호별 용도는 확인하지 않습니다.
2. 승인 카드(판단 근거, 승인하면 만들어질 것)를 보여 주고 멈춥니다.
3. `y`를 누르면 캘린더에 확인 목록이 적힌 집보기 일정을, Discord에 집보기 확인 카드를 만들고 다시 조회해 확인합니다. Discord가 거절되면 일정도 지웁니다. `n`이면 아무것도 바꾸지 않습니다.
4. 결과 상태, 만든 외부 ID, 감사로그의 상태 변화를 출력합니다.

같은 글을 다시 넣으면 이미 처리한 업무라서 새 실행을 만들지 않습니다. 실패(`FAILED`)로 끝난 글만 다시 실행합니다.

같은 글을 다시 넣으면 응답의 `existing`에 그때의 검사(`run_id`, `status`, `checked_at`, `result`)를 알려 주고 새로 검사하지 않습니다(실패·만료는 새로 검사). 성공한 매물을 다시 검사하면 승인 카드 없이 새 결과만 남기고(`status`는 `SKIPPED`) 일정과 Discord 카드는 만들지 않습니다. 거절한 매물은 승인 카드가 다시 나옵니다. 성공·거절한 매물은 같은 주소에 `{"listing": "<매물 번호>", "action": "recheck"}`를 보내 다시 검사합니다.

넣은 글은 API의 `POST /workspaces/{ws}/agents/dog/trigger`에 `{"listing": "<매물 번호>", "action": "delete"}`를 보내 지웁니다. 매물 번호는 글을 넣을 때의 응답(`accepted_id`)이나 기록 카드의 `id`입니다. 접수한 글, 질문, 검사 결과가 함께 지워집니다. 승인 카드, 캘린더 일정, Discord 카드는 남습니다. 끝난 실행의 멈춘 지점 자료(checkpoint)도 바로 지웁니다. 사람이 확인해야 하는 `MANUAL_REQUIRED` 실행의 자료는 남고, 실행 기록과 감사로그도 남습니다. 지우지 않은 글의 자료는 실행이 끝나고 7일 뒤에 지웁니다. 새로 넣은 매물 원문은 `DOG_ENCRYPTION_KEY`로 암호화해 두고 7일 뒤에 지우며, 그 뒤 다시 검사할 때는 읽어 둔 값을 씁니다.

</details>

<details>
<summary><strong>동네 시세 보기</strong></summary>

동 이름과 집 종류를 넣으면 최근 12개월에 신고된 매매·새 전세 계약과, 같은 건물끼리 견준 전세가율을 보여 줍니다. `.env`에 `DATABASE_URL`, `DATA_GO_KR_SERVICE_KEY`, `JUSO_CONFM_KEY`가 필요하고, `uv run --env-file .env python -m globee.core.db`로 테이블을 먼저 만듭니다. 처음 조회하는 구는 1분쯤 걸립니다.

```sh
uv run --env-file .env python -m globee.agents.dog 천호동 빌라
```

</details>

<details>
<summary><strong>멘탈리티제련소</strong></summary>

하소연 글을 정리해 할 일 세금 고지서를 만듭니다. 승인하면 캘린더의 빈 시간부터 10분씩 마감을 적은 할 일을 만들고, Discord에 고지서를 올립니다. 캘린더 일정은 만들지 않습니다. 자동 시험은 가짜 외부 서비스를 쓰며, **실제 서비스로는 아직 확인하지 않았습니다.**

`.env`에 `FORGE_ENCRYPTION_KEY`, `FORGE_HMAC_KEY`(만드는 법은 `.env.example`), `LLM_API_KEY`, `LLM_MODEL`이 필요합니다. `.env`의 값을 쓰는 계정(`LOCAL_OWNER_ID`, `GLOBE_OWNER_IDS`)은 `TODOIST_TOKEN`, `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_CALENDAR_ID`, Discord 봇(`DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID`) 또는 `DISCORD_WEBHOOK_FORGE`도 넣어야 하고, 빠지면 실행이 실패합니다. 다른 계정은 연결하지 않아도 쓸 수 있습니다. `PUT /workspaces/{ws}/agents/forge`로 설치하고, `POST /workspaces/{ws}/agents/forge/trigger`에 `{"text": "오늘 있었던 일"}`을 보냅니다. 정리 결과는 `GET /workspaces/{ws}/agents/forge/view`에서 봅니다. 채팅방 카드에는 칸 수, 시각, 한마디만 나오고 할 일 제목은 웹에서 봅니다. 다른 계정이 Todoist를 연결하지 않으면 할 일을 앱 DB에 두고, 체크한 지 7일이 지나면 지웁니다.

- 넣은 원문은 24시간 안에 지웁니다. 서버가 꺼져 있었다면 켤 때 지웁니다. 제련소를 꺼도 지웁니다.
- 정리 결과는 7일(`report_days`) 뒤에 지웁니다. 일기로 보관한 것은 직접 지울 때까지 남습니다.
- 보관, 보관 풀기, 지우기는 같은 `trigger`에 `{"report": "<정리 번호>", "action": "keep"}`(`unkeep`, `delete`)를 보냅니다. 승인을 기다리는 고지서는 먼저 거절해야 지울 수 있습니다.
- 지우면 원문, 정리 결과, 끝난 실행의 멈춘 지점 자료(checkpoint)가 지워집니다. Todoist 할 일, Discord 고지서, 실행 기록, 감사로그는 남습니다. `MANUAL_REQUIRED` 실행의 자료도 남습니다.

</details>

<a id="translator"></a>
<details>
<summary><strong>번역 요정</strong></summary>

메일로 온 영상과 음성을 받아써서 한국어 ↔ 영어 자막으로 만듭니다. 쓰는 사람의 Gmail과 노트북에서만 돌고, API 서버는 없어도 되지만 Discord 봇은 켜야 합니다.

`.env`의 `GMAIL_OAUTH_FILE`, `HF_TOKEN`, `TRANSLATOR_DIR`을 채우고 [ffmpeg](https://ffmpeg.org/)를 깐 뒤 실행합니다. 두 번째 명령은 몇 GB를 받습니다. 자세한 안내는 [운영 안내](docs/runbook.md#번역-요정)에 있습니다.

```sh
uv run --env-file .env python -m globee.core.db
uv sync --group speech
uv run --env-file .env python -m globee.adapters.google_login
uv run --env-file .env python -m globee.install
uv run --env-file .env --group speech python -m globee.agents.translator   # 켜 두면 5분마다 메일을 봅니다
```

1. 최근 7일 메일에서 영상·음성 첨부와 Google Drive, Dropbox, 네이버 대용량 첨부 링크를 찾아 Discord 카드로 묻습니다. 스팸함은 영상이나 음성이 분명히 든 메일만 묻습니다. **시작**을 누른 뒤에만 파일을 받습니다.
2. 받아쓰기와 화자 구분은 노트북에서 합니다. 한 가지 말이면 반대쪽 말로 옮기고, 적게 쓴 말이 20% 이상이면 한국어, 영어, 둘 다 중에서 고르게 합니다.
3. 번역문의 말투와 줄바꿈을 최대 3번 다듬습니다.
4. 원문과 번역을 각각 `.srt`와 `.txt`로 만듭니다. 모든 파일의 번호와 시간이 같습니다. `.srt`는 자막 프로그램에 넣고, `.txt`는 눈으로 확인합니다. 사람이 확인할 곳은 `.txt`의 자막 번호 옆에 `[❓ 이슈]`로 적습니다.

- **소리는 노트북 밖으로 나가지 않지만, 받아쓴 글은 번역할 때 OpenAI로 갑니다.** 의뢰를 받기 전에 고객의 조건을 확인하세요.
- 고객 주소, 메일 제목, 파일 이름은 공용 DB에 남기지 않습니다. `DISCORD_CHANNEL_ID_TRANSLATOR`를 정하면 카드에 보이고 Discord에도 남으니, 혼자 보는 채널로 정합니다.
- Gmail과 Google Drive는 읽기 권한만 받습니다. 고객에게 답장하거나 결과를 보내지 않습니다.
- 끝낸 단계는 저장해 두어서, 꺼지거나 실패해도 이어서 합니다. 끝난 지 30일이 지난 작업 폴더는 프로그램이 켜져 있을 때 지우니, 필요한 자막은 옮겨 두세요.
- Windows에서 그래픽카드를 쓰려면 NVIDIA 드라이버 580 이상이 필요합니다.

</details>

<details>
<summary><strong>Keycloak과 Phoenix 켜기 (선택)</strong></summary>

내 컴퓨터에서만 쓰는 로그인 서버(Keycloak)와 LLM 사용 기록 화면(Phoenix)입니다. 없어도 에이전트는 동작합니다. Docker를 켠 뒤 실행합니다.

```sh
docker compose -f infra/compose.yml up -d    # 켜기
docker compose -f infra/compose.yml stop     # 끄기. 자료는 남습니다
```

Podman을 쓰면 `docker compose` 대신 `uvx podman-compose`를 씁니다.

| 화면 | 주소 | `.env`에 넣을 값 |
| --- | --- | --- |
| Keycloak 관리 (`admin` / `admin`, 개발용) | http://localhost:8080 | `KEYCLOAK_ISSUER=http://localhost:8080/realms/globee` |
| Phoenix | http://localhost:6006 | `PHOENIX_COLLECTOR_ENDPOINT=http://localhost:6006` |

Phoenix에는 모델, 토큰 수, 걸린 시간, 결과, 실행 번호만 보냅니다. 글, 사진, 답은 보내지 않습니다. 지금은 API 서버에서 부른 LLM만 기록하고, Discord 봇과 터미널 시연은 기록하지 않습니다.

</details>

<a id="api"></a>
<details>
<summary><strong>API 서버와 Discord 봇</strong></summary>

웹 화면이 부를 API입니다. `KEYCLOAK_ISSUER`가 있으면 Keycloak이 발급한 액세스 토큰만 받습니다(시험용 토큰은 쓸 수 없습니다). `SUPABASE_URL`이 있으면 Supabase가 발급한 액세스 토큰만 받고, 익명 로그인 토큰은 거절합니다(비대칭 서명 키를 쓰는 프로젝트여야 합니다. 둘 다 넣으면 서버가 켜지지 않습니다). 둘 다 없으면 시험용 토큰 하나로 로그인하고, 그 토큰을 가진 사람을 데모 사용자로 봅니다. Keycloak 설정 예시는 `infra/keycloak/globee-realm.json`이고, 위의 방법으로 켜면 자동으로 들어갑니다. 예시의 `demo` 계정에는 비밀번호가 없습니다. Keycloak 관리 화면에서 `globee` realm을 고르고 Users → `demo` → Credentials에서 직접 정해야 로그인할 수 있습니다.

캘린더, Todoist, Discord는 글로브마다 따로 연결합니다. 서버에 `CONNECTION_ENCRYPTION_KEY`가 있어야 하고, 글로브 주인만 연결하고 끊을 수 있습니다. 저장한 값은 어떤 응답에도 나오지 않습니다.

- **Discord:** 웹훅 주소를 넣습니다.
- **Todoist:** 토큰을 넣으면 Todoist에 물어보고 저장합니다. 프로젝트를 고르지 않으면 관리함을 씁니다.
- **Google Calendar:** 알려 주는 서비스 계정에 캘린더를 공유하고, 받은 확인 코드를 제목으로 일정을 하나 만든 뒤 캘린더 ID를 넣습니다. 내 캘린더인지 확인하는 과정입니다.

`.env`의 값은 `LOCAL_OWNER_ID`와 `GLOBE_OWNER_IDS`에 적힌 계정만 씁니다. 다른 계정은 연결하지 않아도 일정과 할 일을 앱 안에 저장하며 쓸 수 있습니다.

Discord 봇(질문과 승인 버튼)은 `uv run --env-file .env python -m globee.bot`으로 켭니다. `DISCORD_BOT_TOKEN`을 넣고 봇을 켜지 않으면 봇 글로브의 승인 요청(전세사기탐지 포함)이 웹훅으로도 오지 않습니다.

`DISCORD_BOT_TOKEN`과 `DISCORD_CHANNEL_ID`가 있으면 알림과 승인 뒤의 글(일정 카드, 레시피, 고지서)도 봇 이름으로 그 채널에 올라오고, 웹훅 주소는 없어도 됩니다. 봇에게 그 채널의 **채널 보기, 메시지 보내기, 메시지 기록 보기** 권한을 주세요. 기록 보기가 없으면 올린 글을 확인하지 못합니다. 둘 중 하나라도 없으면 지금처럼 웹훅을 씁니다. 알림은 API 서버가 보내고, 카드와 버튼은 봇이 켜져 있어야 올라옵니다.

봇의 `/매물`(방문 시각은 선택)과 `/일기`는 바로 입력 창을 열어, 적은 글이 채널에 남지 않습니다. `/시세`는 동 이름과 집 종류로 최근 실거래를 본인에게만 보여 주며 매물 판정에는 쓰지 않습니다. 탐지견은 API 서버가 켜져 있어야 실행됩니다. 제련소는 `FORGE_ENCRYPTION_KEY`가 있을 때만 봇 글로브에 설치됩니다.

요정마다 채널을 나누려면 `DISCORD_CHANNEL_ID_<요정 이름 대문자>`(`DOG`, `FRIDGE`, `CALENDAR`, `WORKOUT`, `TRANSLATOR`)를 더 적습니다. 모임(`organizer`)은 `CALENDAR` 채널을 같이 쓰고, 제련소(`forge`)는 늘 `DISCORD_CHANNEL_ID`를 씁니다. 그 요정의 카드, 알림, 결과 글이 그 채널로 가고, 없는 요정은 `DISCORD_CHANNEL_ID`를 씁니다. 명령, 버튼, 말로 시키기는 적은 채널 어디서나 되고(어느 채널에서 시켜도 카드는 그 요정의 채널에 올라옵니다), 봇에게 채널마다 위의 권한을 줘야 합니다. 이미 올린 글은 올렸던 채널에서 확인, 수정, 삭제합니다. `.env`를 바꾼 뒤에는 서버와 봇을 다시 켭니다.

`DISCORD_CHANNEL_ID`와 위에서 적은 채널에서는 `@` 없이 말로도 시킬 수 있습니다(일정 넣기, 영수증 글 적기, 저녁 메뉴, 매물 글 검사). Discord 개발자 화면의 Bot → **Message Content Intent**를 켜야 하고, 켜지 않으면 이 기능만 빼고 켜집니다. `DISCORD_APPROVER_ID`에 적힌 사람의 글만 받습니다. 개발 중에는 ID를 쉼표로 여러 개 적을 수 있고, 적힌 사람은 모두 같은 자료(주인의 일정, 할 일, 기록)를 보고 승인합니다. **그 채널에 적은 글은 모두 어느 일인지 고르기 위해 OpenAI로 보내니, 일기처럼 남기면 안 되는 글은 적지 마세요.** 긴 매물 글은 `/쓰기`, 영수증 사진은 `/영수증`을 씁니다.

```sh
uv run --env-file .env uvicorn globee.main:app
```

끌 때는 `Ctrl+C`를 누릅니다. API로 처음 쓸 때는 `POST /workspaces`(`{"name": "우리 집"}`) → `PUT /workspaces/{ws}/agents/dog` → `POST /workspaces/{ws}/agents/dog/trigger`(`{"text": "매물 글"}`) 순서로 부릅니다.

서버가 켜져 있는 동안 에이전트는 정해 둔 시각(서울 시각)에 스스로 실행되고, 5분마다 만료된 승인과 멈춘 실행을 정리합니다. **전세사기탐지는 접수 뒤 5분 안에 실행되며, 진짜 DB, 캘린더, Discord를 씁니다.**

서버를 켠 뒤 http://localhost:8000/docs 에서 API를 직접 눌러 볼 수 있습니다. 요청에는 `Authorization: Bearer <토큰>` 헤더가 필요합니다. 오른쪽 위의 **Authorize**를 누릅니다. `KEYCLOAK_ISSUER`가 있으면 `client_id`가 `globee-web`인지 확인하고(비밀번호 칸 `client_secret`은 비워 둠) Authorize를 눌러 Keycloak에서 로그인합니다. `SUPABASE_URL`이 있으면 Supabase 액세스 토큰을, 둘 다 없으면 `API_TEST_TOKEN` 값을 넣습니다.

이미 한 번 켠 Keycloak은 realm 파일을 다시 넣지 않습니다. 파일이 바뀌면 관리 화면에서 `globee-web`의 Valid redirect URIs와 Web origins를 직접 고칩니다(Brute force detection은 Realm settings → Security defenses).

| 경로 | 설명 |
| --- | --- |
| `GET /workspaces` | 내 글로브 목록 |
| `POST /workspaces` | 글로브 만들기 (이름) |
| `GET /workspaces/{ws}/agents` | 설치된 에이전트, 설정, 친밀도(`affinity.score` 0~100, `last_active_at`, 함께한 횟수 `together`) |
| `PUT /workspaces/{ws}/agents/{name}` | 에이전트 설치 |
| `PATCH /workspaces/{ws}/agents/{name}` | 설정 바꾸기, 켜기·끄기 |
| `POST /workspaces/{ws}/agents/{name}/trigger` | 사용자 입력 접수 |
| `GET /workspaces/{ws}/agents/{name}/questions` | 에이전트가 지금 묻는 질문 (답은 trigger로) |
| `GET /workspaces/{ws}/agents/{name}/view` | 에이전트가 열어 주는 읽기 전용 화면 |
| `DELETE /workspaces/{ws}/agents/{name}/data` | 그 요정이 모은 내 자료 지우기. 처리 중인 일이 있으면 409 |
| `GET /workspaces/{ws}/runs` | 실행 목록, 상태·에이전트로 거르기, `offset`으로 넘겨 보기 |
| `GET /workspaces/{ws}/counts` | 이 글로브의 `runs`·`approvals`·`outbox`·`audit` 줄 수 |
| `GET /workspaces/{ws}/memos?scope=` | 메모(`team` 또는 `mine`), 최신순 |
| `POST /workspaces/{ws}/memos` | 메모 붙이기(`text` 200자, `color`, `scope`). 종류마다 60개까지 |
| `DELETE /workspaces/{ws}/memos/{memo_id}` | 메모 떼기 |
| `GET /workspaces/{ws}/snacks` | 남은 간식. 친밀도가 오르는 일 하나에 1개 |
| `POST /workspaces/{ws}/agents/{name}/snack` | 간식 하나를 주고 그 요정의 친밀도 올리기 |
| `GET /workspaces/{ws}/keeps` | 추억 물건을 받은 시각 |
| `GET /workspaces/{ws}/connections` | 연결한 앱의 이름. 값은 주지 않음 |
| `PUT`, `DELETE /workspaces/{ws}/connections/{service}` | `discord`, `todoist`, `google_calendar` 연결하기, 끊기 |
| `GET /workspaces/{ws}/connections/google_calendar/code` | 캘린더를 공유할 계정과 확인 코드 |
| `GET`, `PATCH /workspaces/{ws}/agents/forge/todos` | 앱에 저장한 할 일 보기, 체크하기(`PATCH`는 `/{todo_id}`) |
| `GET`, `PUT /workspaces/{ws}/visiting` | 방문 허용, 오늘과 전체 방문 수 |
| `GET`, `POST /workspaces/{ws}/invite` | 초대 코드 보기, 새로 만들기(옛 코드는 바로 막힘) |
| `GET /visit/{code}` | 놀러 가기. 글로브 이름과 켜 둔 요정만 |
| `POST /visit/{code}/guestbook` | 방명록 남기기(200자) |
| `GET`, `DELETE /workspaces/{ws}/guestbook` | 내 방명록 보기, 지우기(`DELETE`는 `/{entry_id}`) |
| `GET /workspaces/{ws}/overview` | 내가 할 일(승인, 질문, 실패), 요정 상태, 간식, 최근 기록 10개 |
| `GET /workspaces/{ws}/agents/{name}/overview` | 그 요정의 현황 글(Discord `/현황`과 같음) |
| `GET /workspaces/{ws}/records` | 에이전트들의 기록 카드, 최신순 |
| `POST /workspaces/{ws}/chat` | 말로 시키기(`text` 4000자). 아래 참고 |
| `GET /runs/{run_id}` | 실행 상세와 감사로그 |
| `POST /runs/{run_id}/retry` | 실패·되돌림·만료로 끝난 실행을 다시 실행 (승인도 새로) |
| `GET /approvals/{run_id}` | 승인 카드 |
| `POST /approvals/{run_id}/decision` | 승인·거절, 선택값(`choice`) |
| `/admin/...` | 실패한 실행, 설정과 바뀐 이력. `ADMIN_IDS`에 적힌 계정만 |

운동 기록과 몸 기록 API는 [운동 에이전트 문서](src/globee/agents/workout/README.md)에 있습니다.

토큰이 없거나 틀리면 401, 내 글로브가 아니면 403, 이미 결정된 승인은 409를 돌려줍니다.

말로 시키기는 적은 글이 어느 요정의 일인지 LLM이 고릅니다.

```json
POST /workspaces/{ws}/chat   {"text": "저녁 뭐 먹지"}
{"status": "accepted", "agent": "fridge", "job": "저녁 메뉴 정하기", "accepted_id": "…"}
```

`status`는 `accepted`(접수함), `sleeping`(그 요정이 꺼져 있어 접수하지 않음. `PATCH`로 켠 뒤 다시 보냅니다), `none`(시킨 말이 아니거나 애매함), `several`(두 가지 이상)입니다. `none`과 `several`은 `agent`, `job`, `accepted_id`가 `null`입니다. `accepted`인데 같은 매물 글이면 `trigger`처럼 `existing`도 함께 옵니다. LLM을 부를 수 없으면 503(`CHAT_UNAVAILABLE`), 요정이 글을 거절하면 422입니다.

</details>

<details>
<summary><strong>서버에 배포하기</strong></summary>

서버 한 대(Ubuntu 24.04)에 Caddy와 systemd로 올리는 스크립트가 [infra/deploy](infra/deploy)에 있습니다. 서버 주소와 키는 레포에 두지 않습니다.

```sh
sudo bash infra/deploy/setup.sh <도메인>                          # 서버에서 처음 한 번
bash infra/deploy/deploy-from-pc.sh <서버 IP> <.pem 경로> [도메인]   # 내 컴퓨터에서 지금 커밋 올리기
```

1. `setup.sh`가 Caddy, uv, 서비스를 준비합니다. 끝나면 서버의 `/etc/globee/globee.env`를 채우고 서비스 계정 파일을 `/etc/globee/sa.json`에 둡니다.
2. `deploy-from-pc.sh`는 커밋하지 않은 변경이 있으면 멈춥니다. 서버에서 코드를 바꾸고, 테이블을 만들고, 모든 표에 행 보안(RLS)을 켠 뒤 다시 켭니다.
3. 마지막에 토큰 없는 요청이 401인지 보고 끝납니다.

- 팀 공용 DB가 아니라 배포용 DB를 씁니다.
- 매물 원문 암호화(`007_dog_secure.sql`)는 그 DB를 쓰는 모두가 새 코드와 `DOG_ENCRYPTION_KEY`를 갖춘 뒤에 적용합니다([운영 안내](docs/runbook.md)).
- API 설명서(`/docs`)는 밖에서 열리지 않습니다. 첫 주소는 `/house/`로 넘어가는데, 화면 코드가 아직 레포에 없어 빈 주소입니다.
- 번역 요정은 서버가 아니라 노트북에서만 돕니다.

</details>

### 웹 화면

[맨 위 시연](#demo)이 글로비 하우스 웹 화면입니다. 화면 코드는 아직 `dev`에 합치기 전이라 이 레포에서는 켤 수 없습니다. 운동 기록 화면은 API 서버를 켠 뒤 http://localhost:8000/workout 에서 볼 수 있습니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- TESTING -->
<a id="testing"></a>
## 테스트와 시험 시나리오

CI와 같은 검사를 로컬에서 돌립니다.

```sh
uv run ruff check src tests
uv run ruff format --check src tests
uv run lint-imports                 # 에이전트끼리 import하지 않는지, 의존 방향 검사
uv run --env-file .env pytest       # DATABASE_URL이 없으면 DB 테스트는 건너뜀
```

DB 테스트는 실행할 때마다 임시 schema를 만들고 끝나면 전부 취소하므로 기존 데이터를 건드리지 않습니다. CI는 실제 Calendar·Todoist·Discord를 호출하지 않습니다.

에이전트마다 아래 시나리오로 승인·중복·복구를 증빙합니다.

| ID | 시험 | 기대 결과 |
| --- | --- | --- |
| T1 | 정상 → 승인 | SUCCEEDED, 외부에 만든 것을 재조회로 확인 |
| T2 | 정상 → 거절 | REJECTED, 외부 변경 없음 |
| T3 | 잘못된 입력 / 깨진 LLM 출력 | 재시도 후 FAILED, 쓰기 없음 |
| T4 | 같은 업무 재수신 | 새 실행 없음, 중복 없음 |
| T5 | 같은 승인 재전송 / 권한 없는 승인 | 둘 다 거부 |
| T6 | 외부 API 오류·timeout | 제한된 재시도, 쓰기는 조회 후 판단 |
| T7 | 첫 번째 쓰기 성공 후 두 번째 쓰기 실패 | 첫 번째를 되돌린 뒤 재조회, COMPENSATED |
| T8 | 되돌리기도 실패 | MANUAL_REQUIRED, 남은 외부 ID와 복구 절차 기록 |

예상 결과와 실제 호출 / 오류 주입 구분은 [docs/test-plan.md](docs/test-plan.md)에 있습니다. 자동 시험은 아래 파일에 있고, 외부 서비스는 가짜라 실제 증빙을 대신하지 않습니다.

* 전세사기탐지: `tests/agents/dog/test_scenarios.py`
* 멘탈리티제련소: `tests/agents/forge/test_scenarios.py`
* 캘린더 요정 흐름: `tests/integration/test_fairies_scenarios.py`

번역 요정은 밖에 쓰지 않아 T1~T8 대신 메일 찾기부터 자막 저장까지의 흐름을 `tests/agents/translator/`에서 시험합니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- ROADMAP -->
<a id="roadmap"></a>
## 로드맵

- [x] 주제·컨셉 확정 (글로비 + 개인 에이전트)
- [x] 아키텍처·에이전트 계약
- [x] CI (Ruff, import 방향 검사, pytest, Gitleaks)
- [ ] core
    - [x] 계약, 상태 전이, 오류 종류
    - [x] 최소 실행기, 승인 대기·재개
    - [x] 보상 실행기
    - [x] 알림(outbox)
    - [ ] 감사로그 내보내기
    - [x] 스케줄러, 승인 자동 만료
    - [x] 웹용 API, 글로브별 권한 (시험용 토큰)
    - [x] 로그인 토큰 검사(Keycloak, Supabase)
    - [x] 외부 앱 연결, 연결 없이 쓰기
    - [x] 초대 코드와 방명록, 내 자료 지우기, 관리자 API
    - [ ] 웹 로그인 화면
    - [x] Postgres Checkpointer로 재시작 후 복구
- [x] 에이전트: 캘린더 요정, 운동, 냉장고지킴이, 모임코스매니저, 멘탈리티제련소, 전세사기탐지, 번역 요정
- [x] Discord 봇: 질문, 승인 버튼, 명령어
- [ ] 에이전트마다 실제 서비스로 T1~T8 확인
- [ ] 번역 요정: 실제 의뢰로 처리 시간과 고친 자막 수 재기
- [ ] 웹 (글로비 하우스)
    - [x] 3D 방, 승인 카드, 대시보드, 놀러 가기 화면과 예시 데이터 시연
    - [ ] `dev`에 합치고 실제 서비스로 확인
- [ ] 다음 에이전트: 프로젝트소생기

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- PROJECT STRUCTURE -->
<a id="project-structure"></a>
## 폴더 구조

```text
├── src/globee/
│   ├── core/          # 계약, 상태, 실행기, 저장소, DB·모델(SQLAlchemy), API, 로그, 스케줄러, 알림
│   ├── agents/        # 에이전트 코드. 각자 자기 폴더만 (calendar/, dog/, forge/, fridge/, organizer/, translator/, workout/)
│   ├── adapters/      # 외부 도구 연결 (google_calendar.py, llm.py, todoist.py, discord.py ...)
│   ├── bot/           # Discord 봇 (python -m globee.bot)
│   ├── web/           # 운동 기록 화면 (/workout)
│   ├── main.py        # API 서버 (uvicorn globee.main:app)
│   ├── install.py     # 봇 글로브와 요정 설치
│   └── demo.py        # 터미널 데모
├── infra/             # Keycloak·Phoenix 실행 설정, 서버 배포 스크립트(deploy/)
├── tests/             # core/, adapters/, agents/{name}/, bot/, integration/
├── docs/              # architecture, test-plan, runbook 등
├── evals/             # 전세사기탐지 LLM 평가
└── images/            # README 그림과 시연 GIF
```

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- CONTRIBUTING -->
<a id="contributing"></a>
## 기여 방법

1. 이슈를 만들고 번호를 받습니다.
2. `dev`에서 브랜치를 만듭니다 (`git switch -c feat/23-dog-graph dev`).
3. 커밋합니다 (`git commit -m "feat(dog): 탐지견 첫 그래프 추가"`).
4. 푸시하고 `dev`로 PR을 엽니다. `dev`에는 PR로만 합칠 수 있습니다.
5. CI가 통과하면 PR을 올린 사람이 스스로 합칩니다.

* 에이전트 코드는 자기 `src/globee/agents/{name}/` 폴더 안에서만 고칩니다.
* `core/`를 고치는 PR은 FakeAgent 테스트가 통과해야 합니다.
* 키, 토큰, `.env`, 실제 개인정보는 커밋하지 않습니다. CI의 Gitleaks가 커밋 이력에서 키를 찾습니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- TEAM -->
<a id="team"></a>
## 팀

| 이름 | 에이전트 |
| --- | --- |
| 이명지 | 운동 에이전트 |
| 원정린 | 캘린더 요정, 냉장고지킴이, 모임코스매니저, 번역 요정 |
| 이승주 | 전세사기탐지, 프로젝트소생기, 멘탈리티제련소 |

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- ACKNOWLEDGMENTS -->
<a id="acknowledgments"></a>
## 참고 및 감사

* [HOUSE-SAFE-PRJ](https://github.com/Jyundev/HOUSE-SAFE-PRJ): 전세사기 검사 항목 기획과 데이터 출처를 참고했습니다. 코드는 가져오지 않았습니다.
* [공공데이터포털](https://www.data.go.kr): 국토교통부 실거래가 데이터
* [Open-Meteo](https://open-meteo.com) (CC BY 4.0): 운동 에이전트의 날씨 데이터
* [Cohere Transcribe 2](https://huggingface.co/CohereLabs/cohere-transcribe-2.0): 번역 요정의 받아쓰기
* [pyannote community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) (CC BY 4.0): 번역 요정의 화자 구분
* [Three.js](https://threejs.org/): 글로비 하우스 3D 화면
* [Best-README-Template](https://github.com/othneildrew/Best-README-Template)
* [Shields.io](https://shields.io)

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



<!-- COPYRIGHT -->
<a id="copyright"></a>
## 저작권

© 2026 Team Globee (이승주, 원정린, 이명지). All rights reserved.

글로비 하우스의 코드, 캐릭터, 이미지, 3D 모델은 저작권자의 허락 없이 복제, 수정, 배포하거나 상업적으로 사용할 수 없습니다. 단, 이 저장소에 포함된 외부 라이브러리, 폰트, 음원 등은 각 원저작자의 라이선스를 따릅니다.

<p align="right">(<a href="#readme-top">맨 위로</a>)</p>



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
