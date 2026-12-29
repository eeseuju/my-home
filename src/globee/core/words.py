"""봇과 알림이 사용자에게 하는 말. 바꿀 때는 여기만 고친다.

에이전트가 만드는 카드 글은 각 에이전트에 있다.
관리자가 화면에서 바꾼 글은 load가 이 값들을 덮어쓴다. 그래서 부를 때 words.이름으로 읽는다.
"""

import re

from sqlalchemy.orm import Session

from globee.core import settings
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

_GROUPS = ("RESULT", "NOTICE")
# 바꾼 글에도 그대로 있어야 하는 것: {자리표시자}와 /명령
_KEEP = re.compile(r"\{[^{}]*\}|/[가-힣]+")
MAX_LENGTH = 200
DEFAULTS: dict[str, str] = {
    **{
        name: value
        for name, value in list(globals().items())
        if name.isupper() and not name.startswith("_") and isinstance(value, str)
    },
    **{
        f"{group}.{state.name}": text
        for group in _GROUPS
        for state, text in globals()[group].items()
    },
}


def check(key: str, text: str) -> str:
    """바꿀 글을 검사해 쓸 모양으로 돌려준다. 앞뒤 공백은 기본 글을 따른다."""
    default = DEFAULTS.get(key)
    if default is None:
        raise ValueError(f"없는 문구예요: {key}")
    body = text.strip()
    if (
        not 0 < len(body) <= MAX_LENGTH
        or "{" in _KEEP.sub("", body)
        or "}" in (_KEEP.sub("", body))
    ):
        raise ValueError(f"{key}: 1~{MAX_LENGTH}자이고 새 자리표시자가 없어야 해요")
    if sorted(_KEEP.findall(body)) != sorted(_KEEP.findall(default)):
        kept = ", ".join(_KEEP.findall(default)) or "없음"
        raise ValueError(f"{key}: 자리표시자와 명령은 그대로 두세요 ({kept})")
    lead = default[: len(default) - len(default.lstrip())]
    return lead + body + default[len(default.rstrip()) :]


def apply(changed: dict[str, str]) -> None:
    """바꾼 글로 덮어쓰고, 나머지는 기본 글로 되돌린다."""
    for key, default in DEFAULTS.items():
        try:
            text = check(key, changed[key]) if key in changed else default
        except ValueError:  # 저장한 뒤에 기본 글이 달라졌다
            text = default
        group, _, state = key.rpartition(".")
        if group:
            globals()[group][S[state]] = text
        else:
            globals()[key] = text


def load(session: Session) -> None:
    apply(settings.value(session, settings.WORDS, {}))
