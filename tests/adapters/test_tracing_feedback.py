"""Phoenix에 보내는 승인·거절 표시."""

from globee.adapters import tracing


def test_sends_only_the_run_and_the_decision(monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append((url, json))
        raise ConnectionError("Phoenix가 꺼져 있다")  # 조용히 넘어간다

    monkeypatch.setattr(tracing.requests, "post", post)
    tracing.send_decision("http://phoenix:6006/", "dog:1", False).join(5)

    [(url, body)] = sent
    assert url == "http://phoenix:6006/v1/session_annotations"
    assert body["data"] == [
        {
            "name": "approval",
            "annotator_kind": "HUMAN",
            "session_id": "dog:1",
            "result": {"label": "rejected", "score": 0},
        }
    ]


def test_off_without_phoenix(monkeypatch):
    monkeypatch.delenv("PHOENIX_COLLECTOR_ENDPOINT", raising=False)
    assert tracing.decision_feedback() is None
