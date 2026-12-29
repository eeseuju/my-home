"""원문과 번역을 Word 파일로 만든다. 확인할 점은 Word 메모로 단다."""

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from globee.agents.translator.rules import clock
from globee.agents.translator.schema import Segment, TranslatedSegment

FONT = "맑은 고딕"
SPEAKER = {"ko": "화자", "en": "Speaker"}


def write(
    path: Path,
    title: str,
    segments: list[Segment],
    language: str,
    translated: dict[int, TranslatedSegment] | None = None,
) -> None:
    """translated에 없는 구간은 원문을 그대로 적는다."""
    document = Document()
    style = document.styles["Normal"]
    style.font.name = FONT  # type: ignore[attr-defined]
    # 한글 글꼴은 따로 적어야 한다
    fonts = style.element.get_or_add_rPr().get_or_add_rFonts()  # type: ignore[attr-defined]
    fonts.set(qn("w:eastAsia"), FONT)
    document.add_heading(title, level=1)
    for segment in segments:
        done = (translated or {}).get(segment.id)
        who = f" {SPEAKER[language]} {segment.speaker}" if segment.speaker else ""
        paragraph = document.add_paragraph()
        paragraph.add_run(f"[{clock(segment.start)}]{who}: ").bold = True
        run = paragraph.add_run(done.text if done else segment.text)
        if done and done.note:
            document.add_comment(run, text=done.note, author="번역 요정", initials="번")
    part = path.with_name(path.name + ".part")
    document.save(str(part))
    try:
        part.replace(path)
    except PermissionError:  # Word에서 열어 둔 파일은 바꿀 수 없다
        part.unlink(missing_ok=True)
        raise
