"""자막 프로그램이 바로 읽는 txt를 만든다. 확장자만 다르고 안은 SRT와 같다."""

from pathlib import Path

from globee.agents.translator.rules import wrap
from globee.agents.translator.schema import Segment, TranslatedSegment


def write(
    path: Path,
    segments: list[Segment],
    translated: dict[int, TranslatedSegment] | None = None,
) -> None:
    """translated에 없는 구간은 원문을 그대로 적는다. 번호와 시간은 늘 원문과 같다."""
    blocks = []
    for segment in segments:
        done = (translated or {}).get(segment.id)
        text = "\n".join(wrap(done.text if done else segment.text))
        when = f"{timecode(segment.start)} --> {timecode(segment.end)}"
        blocks.append(f"{segment.id}\n{when}\n{text}\n")
    save(path, "\n".join(blocks))


def save(path: Path, text: str) -> None:
    """BOM이 있어야 윈도우 프로그램이 한글을 깨뜨리지 않는다."""
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8-sig", newline="\r\n")
    try:
        part.replace(path)
    except PermissionError:  # 다른 프로그램이 잡고 있는 파일은 바꿀 수 없다
        part.unlink(missing_ok=True)
        raise


def timecode(seconds: float) -> str:
    ms = round(seconds * 1000)
    return (
        f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}"
        f":{ms // 1000 % 60:02},{ms % 1000:03}"
    )
