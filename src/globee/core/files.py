"""노트북에 두는 개인 정보 파일."""

import os
from pathlib import Path


def write_private(path: Path, text: str) -> None:
    """만들 때부터 본인만 열 수 있게 하고, 다 적은 뒤에 이름을 붙인다."""
    part = path.with_name(path.name + ".part")
    part.unlink(missing_ok=True)
    made = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(made, "w", encoding="utf-8") as file:
        file.write(text)
    part.replace(path)
