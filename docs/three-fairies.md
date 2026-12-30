# 세 요정 파일 정리본

## 한눈에

```text
정리 요정 ──(확정된 계획을 맡김)──▶ 캘린더 요정 ──승인──▶ Google Calendar + Discord 카드
   ▲ 추천: 모임 식사·빈 주말은 구글시트 먼저(식사는 다음에 음식관광 DB), 없으면 웹 검색 / 선물은 웹 검색만
냉장고 요정 ──승인──▶ 재고 DB, Discord 레시피 카드
   ▲ 영수증, 레시피: 구글시트 먼저 → 만들 것이 3개 미만이면 식품안전나라 레시피 DB

버튼과 명령어: Discord ◀▶ bot/app.py ◀▶ bot/desk.py ◀▶ core의 Runner ◀▶ 요정
```

요정끼리는 서로의 코드를 가져다 쓰지 않는다. `ctx.send("calendar", 요청)`으로 맡긴다.

## 캘린더 요정 `src/globee/agents/calendar/`

| 파일 | 역할 | 들어 있는 것 |
| --- | --- | --- |
| `__init__.py` | 요정 본체 | 요청 접수, 그래프(읽기 → 글 해석 → 겹침 확인 → 승인 → 반영), 승인 카드 |
| `schema.py` | 입력과 LLM 답의 형식 | 일정 요청 형식, 글을 일정으로 바꾸는 지시문과 검사 |
| `models.py` | 테이블 모델 | `calendar_requests` |
| `sql/001_calendar.sql` | 테이블 만들기 | 같은 요청이 두 번 저장되지 않게 하는 유일키 |

## 정리 요정 `src/globee/agents/organizer/`

| 파일 | 역할 | 들어 있는 것 |
| --- | --- | --- |
| `__init__.py` | 요정 본체 | 앞으로 10일 확인, 질문과 답, 추천, 캘린더 요정에게 맡기기 |
| `rules.py` | 판단 규칙 | 시트 읽는 법, 종류·예산 맞추기, 금액과 시간 읽기, 확인할 날짜 |
| `schema.py` | LLM 지시문과 답 형식 | 일정 분류, 목록에서 고르기, 집에서 할 활동 제안 |
| `store.py` | DB 읽기·쓰기 | 관심 목록, 계획, 후보 |
| `models.py`, `sql/001_organizer.sql`, `sql/002_interest_note.sql`, `sql/003_places.sql`, `sql/004_gift_reminder.sql` | 테이블 | `organizer_interests`, `organizer_plans`, `organizer_candidates`, `organizer_places`, `organizer_landmarks` |
| `places.py` | 음식관광 DB 식당을 고르는 규칙 | 받은 자료 정리, 동네 이름 풀기, 거리, 밥집 거르기 |
| `__main__.py` | 식당 자료 새로 받기 | 전체를 받아 `organizer_places`에 저장 |

### 선물은 정할 때까지 끝나지 않는다

```text
START ─새 일정──▶ classify ─▶ ask_first ─준비할래요──▶ open_plan ─▶ (종류·예산 질문)
      ─알림 날──▶ resume ──▶ 멈춘 단계(ask_first 또는 recommend)
      ─추천할 것─▶ recommend ─▶ choose ─고르기────▶ keep ─▶ (구매 질문)
                                       ─다른 선물──▶ next_round
      ask_first, choose ─다음에 알림──▶ snooze
```

| 버튼 | 하는 일 |
| --- | --- |
| 다른 선물 추천받기 | 이미 본 것을 빼고 같은 조건으로 새로 추천한다. 선물을 고른 뒤에도 누를 수 있고, 전에 고른 것은 취소된다 |
| 종류와 예산 다시 적기 | 찾지 못했거나 같은 조건으로 5번 찾아봤을 때 나온다 |
| 다음에 알림 받기 | 단계는 그대로 두고 다음 날 다시 묻는다. 추천 카드는 본 것을 그대로 다시 보여 준다 |
| 선물 준비 안 하기 | 끝낸다. 다시 묻지 않는다 |

- 답하지 않아도 일정 전날까지 하루 한 번 다시 묻는다. 당일에는 새로 묻지 않고, 전날부터는 미루는 버튼이 없다.
- 종류·예산 질문과 구매 질문은 봇만 켜져 있어도 아침 9시에 새 카드로 올라온다.
- 첫 질문과 추천 카드는 9시 정기 실행(API 서버)이나 `/정리`가 있어야 다시 올라온다. 답하지 않은 카드는 24시간 뒤에 만료되므로 그다음 실행 때 다시 묻는다.
- 다시 물을 때 캘린더에서 일정이 없어졌거나 날짜가 바뀌었으면 그 계획은 끝낸다.

## 냉장고 요정 `src/globee/agents/fridge/`

| 파일 | 역할 | 들어 있는 것 |
| --- | --- | --- |
| `__init__.py` | 요정 본체 | 영수증 접수, 저녁 질문, 레시피 추천, 구매 확인, 재고 차감 |
| `rules.py` | 판단 규칙 | 재료 이름 통일, 충분한지 판단, 만들 수 있는 레시피 고르기 |
| `schema.py` | LLM 지시문과 답 형식 | 영수증 읽기, 레시피 재료 정리 |
| `store.py` | DB 읽기·쓰기 | 재고 더하기·빼기, 레시피, 한 끼, 살 것 |
| `models.py`, `sql/001_fridge.sql` | 테이블 | `fridge_receipts`, `_items`, `_recipes`, `_recipe_ingredients`, `_meals`, `_shopping_items`, `_usages` |

## Discord와 설치 `src/globee/`

| 파일 | 역할 |
| --- | --- |
| `bot/app.py` | Discord 화면. 버튼, 고르기, 입력 창, 명령어 11개(`/쓰기`와 `/기록`은 설치된 다른 에이전트도 쓰고, `/매물`·`/일기`는 에이전트가 선언). 누른 사람이 승인자인지 확인 |
| `bot/desk.py` | 창구. 승인 카드와 질문을 모으고, 누른 답을 실행에 전달. Discord를 몰라 따로 시험할 수 있음 |
| `install.py` | 세 요정을 글로브에 설치. 봇을 켜면 저절로 실행됨 |

명령어: `/정리`, `/일정`, `/저녁`, `/영수증`, `/재고`, `/현황`

## 함께 쓰는 코드에서 바꾼 것 (팀 확인 필요)

| 파일 | 바꾼 것 |
| --- | --- |
| `adapters/google_sheets.py` | 새 파일. 시트를 읽기만 한다 |
| `adapters/google_calendar.py` | 일정 하나 읽기, 종일 일정의 제목 고치기와 되돌리기 |
| `core/contract.py` | 질문 형식(`Question`), 질문하는 요정(`Asks`), 다른 요정에게 맡기기(`ctx.send`) |
| `core/runner.py` | 질문·현황 읽기, `ctx.send` 연결 |
| `core/store.py` | 승인 대기 실행과 마지막 시도 조회 |
| `core/models.py`, `core/sql/003_bot_prompts.sql` | 봇이 올린 카드 기록(`bot_prompts`) |
| `agents/__init__.py` | 세 요정 등록 |
| `.env.example`, `pyproject.toml`, `uv.lock` | 새 설정 이름, `discord.py` 추가 |
| `docs/architecture.md` | 등록된 에이전트, Discord 버튼 승인 |

## 시험 `tests/`

| 파일 | 확인하는 것 |
| --- | --- |
| `fairies_world.py` | 가짜 캘린더·Discord·시트·LLM |
| `agents/organizer/test_organizer.py` | 모임, 선물, 빈 주말의 처음부터 끝까지 |
| `agents/fridge/test_fridge.py` | 영수증, 저녁, 구매, 차감, 재료 판단 규칙 |
| `integration/test_fairies_scenarios.py` | T1~T8 |
| `bot/test_bot.py` | 승인자 확인, 버튼과 입력 창, 설치 |
| `adapters/test_google_sheets.py` | 시트 읽기와 오류 |

## 다른 문서

`problem.md` 문제와 자동화 범위 · `tool-contracts.md` 외부 도구와 시트 열 · `test-plan.md` T1~T8 · `runbook.md` 실행과 복구
