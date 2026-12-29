"""코드의 LLM 지시문을 로컬 Phoenix의 Prompts에 연습용으로 올린다.

실행: uv run python -m globee.phoenix_prompts

원본은 코드다. 서버는 Phoenix에서 지시문을 읽지 않는다. 예시 글은 모두 지어낸 것이고
DB, .env, 키는 읽지 않는다.
"""

import hashlib
import json
from dataclasses import dataclass

import requests
from pydantic import BaseModel

from globee.adapters.llm import _make_strict_schema
from globee.agents import AGENTS
from globee.agents.calendar.schema import READ_EVENT, TextEvent
from globee.agents.dog import INSTRUCTIONS as READ_LISTING
from globee.agents.dog.schema import ListingInfo
from globee.agents.forge.prompts import INSTRUCTIONS as SORT_DIARY
from globee.agents.forge.prompts import user_text
from globee.agents.forge.schema import Extraction
from globee.agents.fridge.schema import (
    READ_RECEIPT,
    READ_RECIPES,
    Receipt,
    RecipesOut,
)
from globee.agents.organizer.schema import (
    IDEAS,
    PICK,
    SORT_EVENT,
    EventKind,
    Ideas,
    Picks,
)
from globee.core.chat import PICK_JOB, Pick

URL = "http://localhost:6006"  # 이 컴퓨터의 Phoenix에만 올린다
MODEL = "gpt-6-luna"  # .env.example의 예시. Playground에서 바꿀 수 있다


@dataclass
class Practice:
    name: str  # Phoenix에서 보일 이름
    instructions: str
    example: str  # 지어낸 입력
    schema: type[BaseModel]


def _job_menu() -> str:
    """봇이 고를 때 붙이는 번호 목록과 같은 모양."""
    jobs = [what for agent in AGENTS for what in getattr(agent, "chat_jobs", {})]
    return "\n".join(f"{n}. {what}" for n, what in enumerate(jobs, 1))


def practices() -> list[Practice]:
    return [
        Practice(
            "dog-listing",
            READ_LISTING,
            "서울 가짜구 연습동 12-3 다세대 3층 투룸 전세 2억 1천, 전용 39.6㎡",
            ListingInfo,
        ),
        Practice(
            "forge-sort",
            SORT_DIARY,
            user_text(
                ["아침에 늦게 일어났다", "비가 와서 운동은 못 갔다"], [], ["우리 집"]
            ),
            Extraction,
        ),
        Practice(
            "bot-pick-job",
            f"{PICK_JOB}\n{_job_menu()}",
            "오늘 저녁 뭐 먹지",
            Pick,
        ),
        Practice(
            "calendar-event",
            f"{READ_EVENT}\n- 오늘은 2027-01-04(월)이다.",
            "이번 주 금요일 저녁 7시에 연습 모임",
            TextEvent,
        ),
        Practice(
            "fridge-receipt",
            READ_RECEIPT,
            "이미 있는 이름: 계란\n\n글:\n우유 1개, 두부 2모 샀어",
            Receipt,
        ),
        Practice(
            "fridge-recipes",
            READ_RECIPES,
            "이미 있는 이름: 두부, 간장\n\n[1] 두부조림\n재료: 두부, 간장\n조리법: 굽고 졸인다",
            RecipesOut,
        ),
        Practice("organizer-event-kind", SORT_EVENT, "지민이랑 점심", EventKind),
        Practice(
            "organizer-pick",
            PICK,
            "찾는 것: 가족과 갈 곳\n가는 날: 2027-01-09(토·일)\n동네: 상관없음\n\n목록:\n"
            "1. 연습 미술관 | 종류 place | 위치 가짜동 | 가격 모름 | 정보 실내",
            Picks,
        ),
        Practice("organizer-ideas", IDEAS, "이미 본 활동: 종이접기", Ideas),
    ]


def _body(practice: Practice) -> dict:
    schema = _make_strict_schema(practice.schema.model_json_schema())
    version = {
        "model_provider": "OPENAI",
        "model_name": MODEL,
        "template_type": "CHAT",
        "template_format": "NONE",  # 지시문의 중괄호를 빈칸으로 읽지 않게
        "template": {
            "type": "chat",
            "messages": [
                {"role": "system", "content": practice.instructions},
                {"role": "user", "content": practice.example},
            ],
        },
        "invocation_parameters": {"type": "openai", "openai": {}},
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": practice.schema.__name__,
                "schema": schema,
                "strict": True,
            },
        },
    }
    digest = hashlib.sha256(
        json.dumps(version, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    return {
        "prompt": {
            "name": practice.name,
            "description": "코드의 지시문 복사본(연습용)",
        },
        "version": version | {"metadata": {"code_hash": digest}},
    }


def upload(session: requests.Session, url: str = URL) -> list[str]:
    """코드가 바뀐 것만 새 버전으로 올리고 그 이름을 돌려준다."""
    sent = []
    for practice in practices():
        body = _body(practice)
        found = session.get(
            f"{url}/v1/prompts/{practice.name}/versions",
            params={"limit": 1000},
            timeout=10,
        )
        if found.status_code != 404:
            found.raise_for_status()
            digest = body["version"]["metadata"]["code_hash"]
            # Playground에서 저장한 버전이 위에 있어도 같은 것을 또 올리지 않는다
            if any(
                (old.get("metadata") or {}).get("code_hash") == digest
                for old in found.json()["data"]
            ):
                continue
        session.post(f"{url}/v1/prompts", json=body, timeout=10).raise_for_status()
        sent.append(practice.name)
    return sent


def main() -> None:
    with requests.Session() as session:
        session.trust_env = False  # 프록시나 netrc를 거치지 않는다
        try:
            sent = upload(session)
        except requests.ConnectionError:
            raise SystemExit(f"Phoenix에 연결할 수 없어요: {URL}") from None
    print(f"올림 {len(sent)}개: {', '.join(sent) or '바뀐 것 없음'}")
    print(f"보기: {URL}/prompts")


if __name__ == "__main__":
    main()
