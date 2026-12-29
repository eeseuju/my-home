"""봇과 알림이 사용자에게 하는 말. 바꿀 때는 여기만 고친다.

에이전트가 만드는 카드 글은 각 에이전트에 있다.
"""

from globee.core.contract import ASKING
from globee.core.states import RunStatus as S

_DONE = "✨ 다 했어요!"
_FAILED = "🥲 하지 못했어요. 아무것도 바뀌지 않았어요"
_EXPIRED = "⌛ 하루가 지나서 닫았어요. 아무것도 바뀌지 않았어요"
_UNDONE = "↩️ 중간에 막혀서 처음대로 돌려놨어요"
_CHECK = "🆘 끝까지 못 했어요. 직접 확인해 주세요"

# Discord 카드에 적는 결과
RESULT = {
    S.SUCCEEDED: _DONE,
    S.REJECTED: "🙅 하지 않았어요. 아무것도 바뀌지 않았어요",
    S.EXPIRED: _EXPIRED,
    S.FAILED: _FAILED,
    S.COMPENSATED: _UNDONE,
    S.MANUAL_REQUIRED: f"{_CHECK}. docs/runbook.md를 봐 주세요",
}
# 웹훅 알림. 에이전트가 notices에 적은 글이 있으면 그것이 먼저다
NOTICE = {
    S.WAITING_APPROVAL: "🕯️ 이대로 해도 될까요? 하루 동안 기다릴게요",
    S.SUCCEEDED: _DONE,
    S.SKIPPED: "🍃 이번에는 그냥 넘어갔어요",
    S.FAILED: _FAILED,
    S.EXPIRED: _EXPIRED,
    S.COMPENSATED: _UNDONE,
    S.MANUAL_REQUIRED: _CHECK,
}
ASKED = f"🙋 {ASKING}. 질문에 답해 주세요."
BOT_OFF = " (😴 봇이 꺼져 있어 여기로 알려요)"
REASON = "\n이유: "

# 버튼, 명령, 채팅에 대한 답
ACCEPTED = "📮 접수! 금방 다음 카드가 올라올 거예요"
ACCEPTED_FAILED = "🥲 접수는 했는데 하지 못했어요. 아무것도 바뀌지 않았어요"
ANSWERED = "💌 답 받았어요!"
CLOSED = "🔒 이미 끝난 카드예요"
DECIDED = "✅ 이미 답한 카드예요"
NO_BUTTON = "🤔 없는 버튼이에요"
CANNOT_RESUME = "🧵 멈춘 곳을 못 찾아서 이어 할 수 없어요"
NOT_INSTALLED = "📦 아직 데려오지 않은 요정이에요"
NO_WRITING = "🙊 이 요정은 글을 받지 않아요"
NOTHING = "🫧 지금은 보여 줄 것이 없어요"
NO_MARKET = "📡 지금은 실거래를 못 가져와요. 잠시 뒤 다시 해 주세요"
NO_TRADES = "🔍 이 기간에 신고된 거래가 없어요"
MARKET_AGAIN = "🔁 다시 /시세"
ONE_AT_A_TIME = "☝️ 한 번에 하나만 말해 주세요"
NO_RECORDS = "📭 아직 기록이 없어요"
UNREADABLE = "⚠️ 읽지 못한 기록이 있어요"
TOO_LONG = "✂️ 글이 너무 길어요. /쓰기로 넣어 주세요"
NO_COMMAND = "🔐 이 명령을 쓸 권한이 없어요"
NO_CARD = "🔐 이 카드에 답할 권한이 없어요"
LATER = "⏳ 지금은 할 수 없어요. 잠시 뒤 다시 해 주세요"
UNSURE = "⚠️ 처리됐는지 확인하지 못했어요. 카드나 /현황을 확인해 주세요"
BIG_PHOTO = "🖼️ 8MB 이하의 사진만 받아요"
BAD_PHOTO = "🖼️ 사진을 읽지 못했어요. 다시 올려 주세요"
