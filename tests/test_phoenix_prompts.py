"""지시문 올리기. Phoenix는 가짜다."""

from globee.phoenix_prompts import practices, upload


class Phoenix:
    def __init__(self):
        self.versions: dict[str, list[dict]] = {}

    def get(self, url, **kwargs):
        name = url.split("/")[-2]
        return Reply(self.versions.get(name))

    def post(self, url, json, **kwargs):
        self.versions.setdefault(json["prompt"]["name"], []).append(json["version"])
        return Reply([])


class Reply:
    def __init__(self, data):
        self.status_code, self.data = (404 if data is None else 200), data

    def raise_for_status(self):
        assert self.status_code == 200

    def json(self):
        return {"data": self.data}


def test_uploads_each_once_and_again_only_when_code_changes():
    phoenix = Phoenix()
    assert upload(phoenix) == [p.name for p in practices()]
    assert upload(phoenix) == []
    phoenix.versions["dog-listing"][0]["metadata"] = {}  # 코드가 달라진 것처럼
    assert upload(phoenix) == ["dog-listing"]
