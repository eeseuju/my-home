"""누가 어떤 일을 맡겼는지. 노트북 파일에만 두고 팀이 함께 쓰는 DB에는 넣지 않는다.

봇이 같은 노트북에서 카드를 올릴 때 읽는다. 파일이 없으면 카드에 번호만 나온다.
"""

import os
import re
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ValidationError

from globee.core.files import write_private

FOLDER = "의뢰정보"


class Request(BaseModel):
    sender: str  # 이름과 주소
    subject: str
    preview: str  # 본문 앞부분
    files: list[str]


def base_folder() -> Path:
    chosen = os.environ.get("TRANSLATOR_DIR", "").strip()
    return Path(chosen) if chosen else Path.home() / "Documents" / "번역작업"


def save(base: Path, job_id: UUID, request: Request) -> None:
    folder = base / FOLDER
    base.mkdir(parents=True, exist_ok=True)
    folder.mkdir(mode=0o700, exist_ok=True)
    write_private(folder / f"{job_id}.json", request.model_dump_json(indent=1))


def read(base: Path, job_id: UUID) -> Request | None:
    try:
        text = (base / FOLDER / f"{job_id}.json").read_text(encoding="utf-8")
        return Request.model_validate_json(text)
    except (OSError, ValidationError):
        return None


def plain(text: str, limit: int) -> str:
    """남이 쓴 글을 카드에 한 줄로 넣는다. 가짜 링크나 서식으로 보이지 않게 한다."""
    line = " ".join(text.split())
    line = line if len(line) <= limit else line[: limit - 1] + "…"
    line = re.sub(r"([\\*_~`|>\[\]()#])", r"\\\1", line)
    return re.sub(r"(?i)(https?):", r"\1\\:", line)


def lines(request: Request) -> list[str]:
    shown = [
        f"👤 {plain(request.sender, 100)}",
        f"📌 {plain(request.subject, 150)}",
    ]
    if request.preview:
        shown.append(f"💬 {plain(request.preview, 200)}")
    shown += [f"📎 {plain(name, 100)}" for name in request.files[:8]]
    if len(request.files) > 8:
        shown.append(f"외 {len(request.files) - 8}개")
    return shown
