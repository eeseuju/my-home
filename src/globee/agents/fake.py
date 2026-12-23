"""연습용 에이전트. 외부 도구 대신 메모리에 저장한다. 새 에이전트를 만들 때 견본으로 쓴다."""

from uuid import uuid4

from pydantic import BaseModel, Field

from globee.core.contract import Action, ApprovalCard, PlatformContext
from globee.core.errors import InvalidInput


class FakeConfig(BaseModel):
    prefix: str = Field(default="[연습]", max_length=10)


class FakeAgent:
    name = "fake"
    title = "연습용"
    schedule = None
    run_on_accept = True
    config_model = FakeConfig

    def __init__(self) -> None:
        self.inbox: list[dict] = []
        self.external: dict[str, dict] = {}  # 가짜 외부 도구: external_id -> 내용

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise InvalidInput("text가 필요합니다")
        item = {"id": uuid4().hex, "text": text.strip()}
        self.inbox.append(item)
        return item["id"]

    def collect(self, ctx: PlatformContext) -> list[dict]:
        return list(self.inbox)

    def business_key(self, item: dict) -> str:
        return item["id"]

    def build_graph(self, ctx: PlatformContext):
        raise NotImplementedError("U05에서 만든다")

    def approval_card(self, state: dict) -> ApprovalCard:
        return ApprovalCard(
            title="연습 승인",
            summary=["연습용 에이전트라 항상 승인을 요청해요"],
            planned=["메모리에 메모 1개 만들기"],
        )

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        def create(data: dict, marker: str) -> str:
            external_id = uuid4().hex
            title = f"{ctx.config.prefix} {data['title']}"
            self.external[external_id] = {"title": title, "marker": marker}
            return external_id

        def find(marker: str) -> str | None:
            for external_id, note in self.external.items():
                if note["marker"] == marker:
                    return external_id
            return None

        action = Action(
            name="fake.create_note",
            do=create,
            undo=lambda external_id: self.external.pop(external_id, None),
            verify=lambda external_id: external_id in self.external,
            find_existing=find,
        )
        return {action.name: action}
