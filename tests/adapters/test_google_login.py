import os
import stat
from types import SimpleNamespace

from globee.adapters import google_login


def test_only_the_owner_can_read_the_token(tmp_path, monkeypatch):
    monkeypatch.setenv("GMAIL_OAUTH_FILE", str(tmp_path / "gmail_oauth.json"))
    old = tmp_path / "gmail_token.json"
    old.write_text("old")
    google_login._save(SimpleNamespace(to_json=lambda: "new"))
    assert old.read_text() == "new"
    assert [p.name for p in tmp_path.iterdir()] == ["gmail_token.json"]
    if os.name == "posix":  # 윈도우는 폴더의 권한을 물려받는다
        assert stat.S_IMODE(old.stat().st_mode) == 0o600
