"""번역 요정의 규칙. DB, LLM, 외부 서비스를 모른다."""

import html
import re
from collections.abc import Iterator
from pathlib import PurePath

from globee.adapters.speech import Turn, Word
from globee.agents.translator.schema import (
    Language,
    Segment,
    Transcript,
    TranslationBatch,
)

MEDIA = frozenset(
    ".mp3 .wav .m4a .aac .flac .ogg .opus .wma .amr .aiff .aif"
    " .mp4 .mov .mkv .avi .webm .wmv .m4v .mpg .mpeg .mts .3gp".split()
)
PAUSE = 1.2  # 초. 이보다 오래 쉬면 구간을 나눈다
LONG = 25.0  # 초. 이보다 길면 문장이 끝나는 곳에서 나눈다
MIXED = 0.2  # 적게 쓴 말이 이만큼이면 어느 말로 번역할지 묻는다
BATCH_CHARS = 3000
BATCH_SEGMENTS = 30
_URL = re.compile(r"https://[^\s\"'<>()\[\]]+")
_SENTENCE_END = (".", "?", "!", "。", "…")


def is_media(name: str) -> bool:
    return PurePath(name).suffix.lower() in MEDIA


def find_urls(text: str) -> list[str]:
    """본문의 https 주소. 글과 HTML에 같은 주소가 두 번 있어도 하나로 본다."""
    found = (url.rstrip(".,;") for url in _URL.findall(html.unescape(text)))
    return list(dict.fromkeys(found))


def link_title(text: str, url: str) -> str:
    """메일 본문의 링크에 적힌 파일 이름. 없으면 비어 있다."""
    for tag in re.findall(r"<a\s[^>]*>", text):
        href = re.search(r'\bhref="([^"]*)"', tag)
        title = re.search(r'\btitle="([^"]*)"', tag)
        if href and title and html.unescape(href[1]) == url:
            return html.unescape(title[1]).strip()
    return ""


def mail_query(days: int) -> str:
    """누가 보낼지 몰라서 광고와 소식지만 빼고 본다. 스팸은 Gmail이 뺀다."""
    return (
        f"newer_than:{days}d -in:sent -in:drafts -in:chats"
        " -category:promotions -category:social"
    )


def _speaker_at(word: Word, turns: list[Turn]) -> int | None:
    """가장 많이 겹치는 화자. 겹치지 않으면 0.5초 안의 가까운 화자."""
    best, most = None, -0.5
    for turn in turns:
        overlap = min(word.end, turn.end) - max(word.start, turn.start)
        if overlap > most:
            best, most = turn.speaker, overlap
    return best


def make_segments(words: list[Word], turns: list[Turn]) -> list[Segment]:
    """화자가 바뀌거나 오래 쉬면 나눈다. 단어는 하나도 빼거나 고치지 않는다."""
    groups: list[tuple[int | None, list[Word]]] = []
    for word in words:
        speaker = _speaker_at(word, turns)
        if groups:
            last, group = groups[-1]
            before = group[-1]
            long = word.end - group[0].start > LONG
            if (
                (speaker or last) == last
                and word.start - before.end < PAUSE
                and not (long and before.text.endswith(_SENTENCE_END))
            ):
                group.append(word)
                continue
        groups.append((speaker, [word]))
    return [
        Segment(
            id=n,
            start=group[0].start,
            end=group[-1].end,
            speaker=speaker,
            text=" ".join(w.text for w in group),
            words=group,
        )
        for n, (speaker, group) in enumerate(groups, 1)
    ]


def language_of(text: str) -> Language | None:
    """한국어 문장에는 영어 낱말이 자주 섞여서 한글 쪽을 더 쳐준다. 숫자뿐이면 None."""
    korean = len(re.findall(r"[가-힣]", text))
    english = len(re.findall(r"[A-Za-z]", text))
    if not korean and not english:
        return None
    return "ko" if korean >= english * 0.3 else "en"


def languages(transcript: Transcript) -> tuple[Language, bool]:
    """(주로 쓴 말, 두 말이 섞였는지)."""
    seconds = {"ko": 0.0, "en": 0.0}
    for segment in transcript.segments:
        if found := language_of(segment.text):
            seconds[found] += segment.end - segment.start
    main: Language = "ko" if seconds["ko"] >= seconds["en"] else "en"
    total = sum(seconds.values())
    return main, bool(total) and min(seconds.values()) / total >= MIXED


def targets_for(transcript: Transcript, chosen: str) -> list[Language]:
    """한 가지 말만 쓴 파일은 반대쪽으로, 섞인 파일은 사용자가 고른 쪽으로 번역한다."""
    main, mixed = languages(transcript)
    if mixed and chosen:
        return [one for one in ("ko", "en") if one in chosen.split(",")]  # type: ignore[misc]
    return ["en" if main == "ko" else "ko"]


def to_translate(segments: list[Segment], target: Language) -> list[Segment]:
    """이미 그 말로 한 구간과 숫자뿐인 구간은 그대로 둔다."""
    return [s for s in segments if language_of(s.text) not in (target, None)]


def batches(segments: list[Segment]) -> Iterator[list[Segment]]:
    batch: list[Segment] = []
    size = 0
    for segment in segments:
        full = size + len(segment.text) > BATCH_CHARS or len(batch) >= BATCH_SEGMENTS
        if batch and full:
            yield batch
            batch, size = [], 0
        batch.append(segment)
        size += len(segment.text)
    if batch:
        yield batch


def check_batch(sent: list[Segment], got: TranslationBatch) -> str | None:
    """빠짐, 중복, 빈 번역이 있으면 LLM에게 다시 시킬 말."""
    if [one.id for one in got.segments] != [one.id for one in sent]:
        return f"id를 {[one.id for one in sent]} 순서 그대로 하나씩 돌려주세요."
    if any(not one.text.strip() for one in got.segments):
        return "번역이 빈 구간이 있습니다."
    return None


def clock(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 3600:02}:{whole // 60 % 60:02}:{whole % 60:02}"


def spoken(seconds: float) -> str:
    """'1시간 5분'처럼 읽는 길이."""
    minutes = max(1, round(seconds / 60))
    hours, rest = divmod(minutes, 60)
    return " ".join(p for p in (hours and f"{hours}시간", rest and f"{rest}분") if p)
