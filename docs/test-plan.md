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

시험 파일: `tests/integration/test_fairies_scenarios.py`, T5b는 `tests/test_bot.py`.

## 실제 서비스로 할 때

1. T1: `/정리`로 시작해 승인까지 간다. 예약 실행 증빙은 09:00 실행을 하루 기록한다.
2. T7: 승인 카드가 올라온 뒤 `DISCORD_WEBHOOK_CALENDAR`의 웹훅을 Discord에서 지우고 승인한다.
   캘린더 제목이 원래대로인지 확인하고, 웹훅을 새로 만들어 `.env`를 고친다.
3. T5b: 다른 Discord 계정으로 같은 버튼을 누른다.
4. 실행 ID, 외부 ID, 변경 전후 화면을 위 표의 마지막 칸에 적는다. 실패한 첫 결과도 지우지 않는다.
