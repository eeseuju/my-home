# T1~T8 시험 계획

흐름: 일정 요청 → 겹침 확인 → 승인 → 캘린더 변경 → Discord 카드.

**지금 상태:** 아래 자동 시험은 모두 가짜 도구로 통과했다. **실제 서비스로 한 시험은 아직 없다.**

| ID | 입력 | 예상 상태 | 예상 외부 변경 | 자동 시험 | 실제 서비스 결과 |
| --- | --- | --- | --- | --- | --- |
| T1 | 요청 → 승인 | SUCCEEDED | 일정 1개, 카드 1개 | `test_t1_approved` | |
| T2 | 요청 → 거절 | REJECTED | 없음 | `test_t2_rejected` | |
| T3 | 잘못된 LLM 답 | FAILED | 없음 | `test_t3_bad_llm_answer` | 주입 |
| T4 | 같은 요청을 다시 | 새 실행 없음 | 추가 없음 | `test_t4_same_event_again` | |
| T5a | 같은 승인을 다시 | 그대로 | 추가 없음 | `test_t5a_same_approval_again` | |
| T5b | 다른 사람이 누름 | 그대로 | 없음 | `test_t5b_stranger_cannot_answer` | |
| T6 | 카드 결과를 모름 | MANUAL_REQUIRED | 다시 보내지 않음 | `test_t6_unknown_write_is_not_sent_again` | 주입 |
| T7 | 카드 거절 | COMPENSATED | 일정이 원래대로 | `test_t7_card_fails_and_calendar_is_restored` | |
| T8 | 카드 거절 + 복원 실패 | MANUAL_REQUIRED | 일정 변경이 남음 | `test_t8_restore_fails` | 주입 |

시험 파일: `tests/integration/test_fairies_scenarios.py`, T5b는 `tests/bot/test_bot.py`.

## 실제 서비스로 할 때

1. T1: `/정리`로 시작해 승인까지 간다. 예약 실행 증빙은 09:00 실행을 하루 기록한다.
2. T7: 승인 카드가 올라온 뒤 `DISCORD_WEBHOOK_CALENDAR`의 웹훅을 Discord에서 지우고 승인한다.
   캘린더 제목이 원래대로인지 확인하고, 웹훅을 새로 만들어 `.env`를 고친다.
   봇을 쓰면 웹훅 대신 봇의 "메시지 보내기" 권한을 끄고, 확인한 뒤 다시 켠다.
3. T5b: 다른 Discord 계정으로 같은 버튼을 누른다.
4. 실행 ID, 외부 ID, 변경 전후 화면을 위 표의 마지막 칸에 적는다. 실패한 첫 결과도 지우지 않는다.

## 전세사기탐지 T1~T8 예상 결과

2026-12-25에 확정했다. 시험한 뒤에는 이 표를 고치지 않고 실제 결과를 따로 적는다.
자동 시험은 `tests/agents/dog/test_scenarios.py`에 있고 외부 서비스는 가짜다. **실제 서비스로 한 시험은 아직 없다.**

| ID | 넣는 것 | 예상 상태 | 예상 외부 변경 | 되돌리기 | 실제 / 주입 |
| --- | --- | --- | --- | --- | --- |
| T1 | 주소·보증금·면적이 있는 전세 글 → 5분 스케줄 → 승인 | `SUCCEEDED` | 승인 전 0. 승인 뒤 일정 1, 할 일 1. 둘 다 다시 조회 | 없음 | 실제 |
| T2 | T1과 다른 정상 글 → 거절 | `REJECTED` | 없음 | 없음 | 실제 |
| T3-1 | 주소가 없는 전세 글 | `SKIPPED`. 승인 카드 없이 주소를 묻는 질문이 생김 | 없음 | 없음 | 실제 |
| T3-2 | 정상 글, LLM 출력은 깨뜨림 | `FAILED`. LLM 호출은 모두 3번 이내 | 없음 | 없음 | LLM 출력 주입 |
| T4 | T1과 같은 글을 다시 넣고 다음 스케줄까지 기다림 | 새 실행 없음. T1의 실행 그대로 | 추가 없음 | 없음 | 실제 |
| T5-1 | T1의 승인을 한 번 더 보냄 | HTTP 409. `SUCCEEDED` 그대로 | 추가 없음 | 없음 | 실제 |
| T5-2 | 승인 대기 중인 실행에 토큰 없이, 이어서 다른 사용자로 승인 | HTTP 401, 403. `WAITING_APPROVAL` 그대로 | 없음 | 없음 | 실제 |
| T6-1 | 실거래가 조회 timeout | 2번 더 시도한 뒤 `FAILED` | 없음 | 없음 | timeout 주입 |
| T6-2 | 일정은 만들어졌는데 응답을 잃음 | 만든 일정을 찾아 `SUCCEEDED` | 일정 1(중복 없음), 할 일 1 | 없음 | 만들기는 실제, 응답 유실 주입 |
| T6-3 | 할 일 만들기 timeout, 조회도 안 됨 | `MANUAL_REQUIRED` | 일정 1 남음, 할 일은 알 수 없음 | 사람이 확인 | 주입 |
| T7 | 일정을 만든 뒤 Todoist가 분명히 거절 | `COMPENSATED` | 일정을 만들었다가 지움. 다시 조회해 없음. 할 일 0 | 일정 삭제 성공 | 일정 만들기·지우기는 실제, 거절 주입 |
| T8 | T7과 같은데 일정 지우기도 실패 | `MANUAL_REQUIRED` | 일정 1 남음 | 실패. 남은 일정 ID와 손으로 지우는 방법을 기록 | 주입 |
