"""공통 오류. 이름보다 "그다음에 무엇을 할지"로 나눈다. 메시지에 키나 사용자가 쓴 글을 넣지 않는다."""


class InvalidInput(Exception):
    """사용자 입력이 잘못됐다. 접수하지 않는다."""


class Busy(InvalidInput):
    """처리 중인 일이 있어 지금은 지울 수 없다."""


class HandoffRefused(InvalidInput):
    """다른 글로브로 넘기지 못했다. 확실히 접수되지 않았으니 원래 글을 지우지 않는다."""


class HandoffUnknown(Exception):
    """받는 쪽에 저장됐는지 모른다. 원래 글을 지우지 않는다. 다시 넘겨도 된다."""


class ToolError(Exception):
    """외부 도구 오류의 부모. 아래 네 가지 중 하나로 바꿔서 던진다."""


class RetryableError(ToolError):
    """조회가 잠깐 안 된다. 정해진 횟수만 다시 시도한다."""


class RejectedError(ToolError):
    """도구가 분명히 거절했다. 외부에는 반영되지 않았다."""


class ResultUnknownError(ToolError):
    """쓰기를 보냈는데 됐는지 모른다. 다시 보내기 전에 먼저 조회한다."""


class LookupUnavailable(ToolError):
    """있는지 없는지 확인할 수 없다. 사람이 확인해야 한다."""
