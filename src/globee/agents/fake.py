"""연습용 에이전트. 외부 도구 대신 메모리에 저장한다. 새 에이전트를 만들 때 견본으로 쓴다."""

from typing import TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from globee.core.contract import (
    Action,
    AgentConfig,
    ApprovalCard,
    PlatformContext,
    Step,
)
from globee.core.errors import InvalidInput


class FakeConfig(AgentConfig):
    prefix: str = Field(default="[연습]", max_length=10)


class FakeState(TypedDict, total=False):
    item: dict  # collect가 돌려준 대상 하나
    title: str  # 만들 메모 제목. 비어 있으면 할 일이 없다


class FakeAgent:
    name = "fake"
    title = "연습용"
    schedule: str | None = None
    run_on_accept = True
    config_model: type[BaseModel] = FakeConfig

    def __init__(self) -> None:
        self.inbox: list[dict] = []
        self.external: dict[str, dict] = {}  # 가짜 외부 도구: external_id -> 내용

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise InvalidInput("text가 필요합니다")
        item = {
            "id": uuid4().hex,
            "installation_id": ctx.installation_id,
            "text": text.strip(),
        }
        self.inbox.append(item)
        return item["id"]

    def collect(self, ctx: PlatformContext) -> list[dict]:
        # 다른 글로브에 접수된 글을 가져오지 않는다
        mine = ctx.installation_id
        return [item for item in self.inbox if item["installation_id"] == mine]

    def business_key(self, item: dict) -> str:
        return item["id"]

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        def plan(state: FakeState) -> dict:
            text = state["item"]["text"]
            if text == "할 일 없음":
                return {"title": ""}
            # 설정은 승인 전에만 쓴다. 기다리는 동안 바뀌어도 카드에서 본 대로 만든다
            return {"title": f"{ctx.config.prefix} {text}"}

        def approval(state: FakeState) -> dict:
            # 재개하면 이 노드는 처음부터 다시 돈다. 여기서 외부에 쓰지 않는다
            ctx.request_approval(self.approval_card(state))
            return {}

        def execute(state: FakeState) -> dict:
            ctx.execute([Step("fake.create_note", {"title": state["title"]})])
            return {}

        graph = StateGraph(FakeState)
        graph.add_node("plan", plan)
        graph.add_node("approval", approval)
        graph.add_node("execute", execute)
        graph.add_edge(START, "plan")
        graph.add_conditional_edges(
            "plan", lambda state: "approval" if state["title"] else END
        )
        graph.add_edge("approval", "execute")
        graph.add_edge("execute", END)
        return graph

    def approval_card(self, state: FakeState) -> ApprovalCard:
        return ApprovalCard(
            title="연습 승인",
            summary=["연습용 에이전트라 항상 승인을 요청해요"],
            planned=["메모리에 메모 1개 만들기"],
        )

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        def create(data: dict, marker: str) -> str:
            external_id = uuid4().hex
            self.external[external_id] = {"title": data["title"], "marker": marker}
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
