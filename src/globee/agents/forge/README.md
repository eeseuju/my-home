# 멘탈리티제련소 (`forge`)

하소연이나 일기 글을 받아 내용을 정리하고, 할 일 세금 고지서(10분 단위 할 일)를 제안해 승인 후 등록하는 에이전트입니다.

> 코드 위치: `src/globee/agents/forge/` · 실행 주기: 접수 즉시 실행 + 매시간 정리 (`0 * * * *`, 앱 시작 직후에도 밀린 삭제 실행)

## 무엇을 하나요?

1. 글을 암호화해 저장하고 LLM으로 문장 분류·정리를 수행합니다.
2. 위험한 말이 감지되면 글을 저장하지 않거나 할 일 만들기를 멈추고 도움 안내를 보여 줍니다.
3. 핑계 글자 비중으로 10분짜리 할 일 칸 수(`max_blocks` 이하)를 계산하고, 캘린더 빈 시간(2일 안)을 찾습니다.
4. 승인 카드를 보여 주고 멈춥니다. (Discord 카드에는 핑계 비중과 할 일 제목을 빼고 칸 수·시각만 표시)
5. 매시간(및 서버 기동 직후) 23시간(`RAW_HOURS = 23`)이 지난 원문과 보관 기간이 지난 정리를 지웁니다. 제련소를 꺼 두어도 삭제는 계속 돕니다.

## 넣는 것

- **글 제출:** `POST /workspaces/{ws}/agents/forge/trigger`에 `{"text": "<10~3,000자 글>"}` 또는 Discord `/일기` (입력 창으로만 받음)
- **질문 답하기:** `{"question": "<질문 번호>", "answer": "<답>"}` (다른 글로브로 넘길지 등)
- **정리 관리:** `{"report": "<정리 번호>", "action": "keep" | "unkeep" | "delete"}`
  - `keep`: 일기로 보관 (직접 지울 때까지 유지)
  - `delete`: 원문·정리 결과·끝난 실행의 멈춘 지점 자료 삭제 (승인 대기 중이면 먼저 거절해야 함)
- **결과 보기:** `GET /workspaces/{ws}/agents/forge/view` (선택: `?report_id=...`, `?kept=true|false`)

## 승인하면 생기는 것

- **Todoist:** 칸 수만큼 10분 단위 할 일 생성 (`todo_title_mode`에 따라 행동 제목 또는 `제련 1/N`)
- **Google Calendar:** `제련 실행` 일정 1개 생성 (설명란은 비움)
- **Discord:** `🧾 할 일 세금 고지서 · 10분 × N칸 · 시작 YYYY-MM-DD HH:MM` 메시지 게시 (칸 수와 시각만)

## 설정값

| 이름 | 기본값 / 범위 | 뜻 |
| --- | --- | --- |
| `max_blocks` | `6` (1~6) | 최대 할 일 칸 수 (1칸 = 10분) |
| `window` | `"19:00-22:00"` | 빈 시간을 찾을 시간대 (`08:00~23:00` 안, 60분 이상) |
| `humor` | `"gentle"` (`gentle` / `off`) | 한마디 표시 여부 |
| `report_days` | `7` (1~30) | 일기로 보관하지 않은 정리 결과 보관 기간 (일) |
| `todo_title_mode` | `"action"` (`action` / `neutral`) | Todoist 할 일 제목을 행동 문장으로 쓸지 중립 번호로 쓸지 |

필요한 환경 변수: `DATABASE_URL`, `FORGE_ENCRYPTION_KEY`, `FORGE_HMAC_KEY`(32자 이상), `LLM_API_KEY`, `LLM_MODEL`, `TODOIST_TOKEN`, `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_CALENDAR_ID`, Discord 봇(`DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID`) 또는 `DISCORD_WEBHOOK_FORGE`

## 켜는 법

```sh
uv run --env-file .env python -m globee.core.db
uv run --env-file .env uvicorn globee.main:app
uv run --env-file .env python -m globee.bot        # /일기 명령 사용 시
```

API에서 설치할 때는 `PUT /workspaces/{ws}/agents/forge`로 설치합니다. 봇 글로브에는 `FORGE_ENCRYPTION_KEY`가 있을 때만 설치됩니다.

## 하지 않는 것

- **채팅 말로 일기 받기 금지:** 글이 채널에 남지 않도록 `/일기` 입력 창이나 API로만 받습니다.
- **원문 장기 보관 금지:** 원문은 암호화해 두고 24시간 약속에 따라 23시간 기준으로 삭제합니다.
- **민감 내용 노출 금지:** 기록 목록, Checkpointer, Discord 고지서·카드에 원문·문장 분류·KPT·한마디를 넣지 않습니다.
- **위험 문장 진행 금지:** 위험한 말이 감지되면 할 일·일정·고지서를 만들지 않습니다.
- **자동 외부 변경 금지:** 승인 전에는 Todoist·캘린더·Discord에 쓰지 않습니다.
