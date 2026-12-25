# 전세사기탐지 (`dog`)

전월세 매물 글을 받아 실거래가와 건축물대장으로 참고용 전세가율·건물 용도를 확인하고, 승인하면 집보기 일정과 확인할 일을 만드는 에이전트입니다.

> 코드 위치: `src/globee/agents/dog/` · 실행 주기: 5분마다 (`*/5 * * * *`, 접수 뒤 바로 실행되지 않고 스케줄이 처리)

## 무엇을 하나요?

1. 매물 글에서 LLM으로 주소, 보증금, 월세, 전용면적, 층, 집 종류를 읽습니다.
2. 글에 보증금·번지·집 종류·전용면적 등이 빠지면 질문으로 하나씩 다시 묻습니다.
3. 도로명주소 검색, 국토부 실거래가, 건축물대장 표제부로 전세가율과 건물 용도를 확인합니다.
   - 전세가율: 같은 지번(건물) 우선, 부족하면 같은 동(연립·다세대는 건축연도도 확인)과 비교합니다.
   - 건물 용도: 주택이 아니면 🔴, 다른 용도가 섞이거나 오피스텔이면 🟡, 용도를 모르면 🟢 대신 🟡으로 낮춥니다.
4. 승인 카드를 보여 주고 멈춥니다.
5. `view` 기능(`python -m globee.agents.dog ...`)으로 동네 시세 보기를 따로 조회할 수 있습니다.

## 넣는 것

- **매물 검사:** `POST /workspaces/{ws}/agents/dog/trigger` 또는 Discord `/매물`
  - `text`: 1자 이상 5,000자 이하 매물 글 (전화번호는 LLM에 보내기 전에 가림)
  - `visit_at`: 희망 방문 시각 (선택)
- **질문 답하기:** `{"question": "<질문 번호>", "answer": "<답>"}` (1~100자)
- **매물 삭제:** `{"listing": "<매물 번호>", "action": "delete"}` (승인 대기 중이면 먼저 거절해야 함)
- **동네 시세 조회:** `GET /workspaces/{ws}/agents/dog/view` 또는 터미널 `python -m globee.agents.dog [지역] 동이름 집종류`

## 승인하면 생기는 것

- **Google Calendar:** `[전세] {등급} {동 단위 주소} 집보기` 일정 (번지는 넣지 않음, 겹치는 일정이 있으면 카드에 경고 후 승인 시에만 겹쳐서 생성)
- **Todoist (`TODOIST_TOKEN`이 있을 때만):** `[집보기 확인] {동 단위 주소}` 할 일과 체크리스트 (등기부, 소유자, 용도·위반건축물, 국세·지방세, 선순위 보증금, 보증보험, 시세 재확인, 전입신고·확정일자)

## 설정값

| 이름 | 기본값 / 범위 | 뜻 |
| --- | --- | --- |
| `danger_ratio_pct` | `80` (60~80) | 🔴 위험 기준 전세가율 (%) |
| `caution_ratio_pct` | `70` (50~70) | 🟡 주의 기준 전세가율 (%). 위험 기준보다 낮아야 함 |
| `visit_minutes` | `60` (30~180) | 집보기 일정 길이 (분) |

필요한 환경 변수: `DATABASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `DATA_GO_KR_SERVICE_KEY`, `JUSO_CONFM_KEY`, `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_CALENDAR_ID` (선택: `TODOIST_TOKEN`, Discord 봇/웹훅 설정)

## 켜는 법

```sh
uv run --env-file .env python -m globee.core.db
uv run --env-file .env uvicorn globee.main:app             # API 서버 (5분 스케줄 실행)
uv run --env-file .env python -m globee.demo "매물 글"      # 터미널 데모 (실제 DB·캘린더·Todoist 사용)
uv run --env-file .env python -m globee.agents.dog 천호동 빌라  # 동네 시세 보기
```

API에서 설치할 때는 `PUT /workspaces/{ws}/agents/dog`로 설치합니다.

## 하지 않는 것

- **링크 열기 금지:** 링크만 넣으면 열지 않고 매물 글을 복사해 붙여 넣으라고 안내합니다.
- **법률 판단 아님:** 실거래가 기반 참고용이며, 등기부·세금 체납·선순위 보증금 등은 직접 확인해야 합니다.
- **호별 용도·위반건축물 미확인:** 건축물대장 표제부의 건물 전체 용도만 확인합니다.
- **월세 제외:** 월세가 있으면 검사하지 않고 `SKIPPED`로 끝냅니다.
- **채팅방 번지 미노출:** Discord 승인 카드·캘린더·Todoist·기록 카드에는 번지와 원문을 넣지 않습니다.
- **자동 외부 변경 금지:** 승인 전에는 일정과 할 일을 만들지 않습니다.
