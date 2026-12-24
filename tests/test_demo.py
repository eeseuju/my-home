"""터미널 시연이 질문 계약(Question)대로 읽고 답하는지 확인한다."""

from dataclasses import asdict
from types import SimpleNamespace

from globee.core.contract import Question
from globee.demo import answer_question


def test_number_is_sent_as_option_value(monkeypatch, capsys):
    sent = []
    runner = SimpleNamespace(submit=lambda installation, payload: sent.append(payload))
    asked = Question(
        "1:1", "어떤 집인가요?", ["안내"], {"villa": "빌라", "apt": "아파트"}
    )
    monkeypatch.setattr("builtins.input", lambda _: "2")

    answer_question(runner, "설치", asdict(asked))

    assert sent == [{"question": "1:1", "answer": "apt"}]
    shown = capsys.readouterr().out
    assert "어떤 집인가요?" in shown and "안내" in shown and "2) 아파트" in shown
