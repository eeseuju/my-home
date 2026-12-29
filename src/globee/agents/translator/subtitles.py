"""자막 파일을 만든다. srt는 자막 프로그램에 넣고, txt는 눈으로 보며 확인한다."""

from pathlib import Path

from globee.agents.translator.rules import wrap
from globee.agents.translator.schema import Segment


def write(
    path: Path,
    segments: list[Segment],
    translated: dict[int, list[str]] | None = None,
    issues: dict[int, str] | None = None,
) -> None:
    """path에 확장자를 붙여 srt와 txt를 만든다. 번호와 시간은 늘 원문과 같다.

    translated에 없는 구간은 원문을 그대로 적는다. 이슈는 txt의 번호 옆에만 단다.
    자막 프로그램은 번호 줄에 글이 있으면 앞 자막의 글로 읽는다.
    """
    clean, marked = [], []
    for segment in segments:
        text = "\n".join((translated or {}).get(segment.id) or wrap(segment.text))
        when = f"{timecode(segment.start)} --> {timecode(segment.end)}"
        issue = (issues or {}).get(segment.id)
        mark = f" [❓ {issue}]" if issue else ""
        clean.append(f"{segment.id}\n{when}\n{text}\n")
        marked.append(f"{segment.id}{mark}\n{when}\n{text}\n")
    # 이름에 점이 있을 수 있어 with_suffix를 쓰지 않는다
    save(path.with_name(f"{path.name}.srt"), "\n".join(clean))
    save(path.with_name(f"{path.name}.txt"), "\n".join(marked))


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
