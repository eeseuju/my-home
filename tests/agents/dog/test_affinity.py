"""탐지견 친밀도: 같은 매물 글은 한 번만 오른다. 원문은 남기지 않는다."""

from contextlib import nullcontext

from globee.agents.dog import DogAgent
from globee.core.models import AffinityEvent
from globee.core.runner import Runner


def test_same_listing_earns_once(session, install):
    def db():
        return nullcontext(session)

    runner = Runner([DogAgent(db=db)], db=db)
    installation = install(agent="dog")

    for text in ("망원동 12-3 전세 2억", "망원동  12-3 전세 2억", "합정동 전세 1억"):
        runner.submit(installation, {"text": text})

    events = session.query(AffinityEvent).all()
    assert [e.reason for e in events] == ["listing", "listing"]
    assert not any("망원동" in e.dedup_key for e in events)
