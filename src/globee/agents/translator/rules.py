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
PAUSE = 0.7  # 초. 이보다 오래 쉬면 자막을 나눈다
SHORT = 1.0  # 초. 이보다 짧은 문장은 다음 문장과 한 장에 둔다
LONG = 6.0  # 초. 자막 한 장의 가장 긴 시간
LINE: dict[Language, int] = {"ko": 20, "en": 42}  # 한 줄의 글자 수. 한 장은 두 줄까지
# 꾸미는 말과 꾸밈받는 말이 떨어질 때만 LINE을 넘어 여기까지 쓴다
LINE_MOST: dict[Language, int] = {"ko": 24, "en": 42}
ISSUE_MOST = 60  # 이슈가 이보다 길면 자른다
ALONE = 3  # 이보다 길어야 한 줄로 따로 둔다
MIXED = 0.2  # 적게 쓴 말이 이만큼이면 어느 말로 번역할지 묻는다
BATCH_CHARS = 3000
BATCH_SEGMENTS = 60
BATCH_ENOUGH = 40  # 이만큼 모이면 문장이 끝나는 곳에서 끊어 보낸다
_URL = re.compile(r"https://[^\s\"'<>()\[\]]+")
_SENTENCE_END = (".", "?", "!", "。", "…")
_NOT_END = frozenset(("mr.", "mrs.", "ms.", "dr.", "vs.", "st.", "no."))
# 긴 문장은 이 말의 앞(영어)이나 뒤(한국어)에서 나누면 읽기 좋다
_CLAUSE = frozenset(
    "and but or so because that which who when where while if how what".split()
)
_PHRASE = frozenset("to from for with as than into about".split())
_AFTER = ("고", "며", "서", "면", "는데", "은데", "지만", "니까", "도록", "려고")


def is_media(name: str) -> bool:
    return PurePath(name).suffix.lower() in MEDIA


def is_wanted(name: str) -> bool:
    """받을 파일. zip은 풀어 봐야 음성이나 영상이 있는지 안다."""
    return is_media(name) or name.lower().endswith(".zip")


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
    """자막 한 장씩 나눈다. 단어는 하나도 빼거나 고치지 않는다."""
    groups: list[tuple[int | None, list[Word]]] = []
    for word in words:
        speaker = _speaker_at(word, turns)
        if groups:
            last, group = groups[-1]
            before = group[-1]
            ended = _ends(before) and before.end - group[0].start >= SHORT
            if (
                (speaker or last) == last
                and word.start - before.end < PAUSE
                and not ended
            ):
                group.append(word)
                continue
        groups.append((speaker, [word]))
    found: list[Segment] = []
    for speaker, group in groups:
        for part in _cut(group):
            start = part[0].start
            if found:  # 자막끼리 겹치지 않게
                start = max(start, found[-1].end)
            found.append(
                Segment(
                    id=len(found) + 1,
                    start=start,
                    end=max(part[-1].end, start + 0.1),
                    speaker=speaker,
                    text=_text(part),
                    words=part,
                )
            )
    return found


def _text(words: list[Word]) -> str:
    return " ".join(w.text for w in words)


def _ends(word: Word) -> bool:
    return word.text.endswith(_SENTENCE_END) and word.text.lower() not in _NOT_END


def _cut(words: list[Word]) -> list[list[Word]]:
    """한 장에 안 들어가면 가장 읽기 좋은 곳에서 둘로 나눈다."""
    if len(words) == 1 or (
        words[-1].end - words[0].start <= LONG and _fits(_text(words))
    ):
        return [words]
    whole = len(_text(words))

    def cost(at: int) -> float:
        before, after = words[at - 1], words[at]
        uneven = abs(whole - 2 * len(_text(words[:at]))) / whole
        good = min(max(after.start - before.end, 0), 0.5)
        if before.text.endswith((*_SENTENCE_END, ",", ";", ":")):
            good += 0.8
        elif after.text.lower() in _CLAUSE or before.text.endswith(_AFTER):
            good += 0.5
        elif after.text.lower() in _PHRASE:
            good += 0.2
        return uneven - good

    at = min(range(1, len(words)), key=cost)
    return [*_cut(words[:at]), *_cut(words[at:])]


def _fits(text: str) -> bool:
    return max(map(len, wrap(text))) <= LINE[language_of(text) or "en"]


def wrap(text: str) -> list[str]:
    """한 줄, 또는 길이가 비슷한 두 줄."""
    words = text.split()
    text = " ".join(words)
    if len(text) <= LINE[language_of(text) or "en"] or len(words) < 2:
        return [text]
    pairs = [
        (" ".join(words[:at]), " ".join(words[at:])) for at in range(1, len(words))
    ]
    return list(min(pairs, key=lambda pair: max(map(len, pair))))


def tidy(lines: list[str], target: Language) -> list[str]:
    """빈 줄을 빼고, 한 줄에 들어가는 자막은 나누지 않는다."""
    lines = [" ".join(line.split()) for line in lines if line.strip()]
    whole = " ".join(lines)
    return [whole] if len(whole) <= LINE[target] else lines


def check_lines(lines: list[str], target: Language) -> str | None:
    """자막 한 장의 모양이 틀렸으면 그 이유."""
    if len(lines) > 2:
        return "두 줄까지만 쓸 수 있습니다"
    if len(lines) == 1 and len(lines[0]) > LINE[target]:
        return f"{LINE[target]}자가 넘으면 두 줄로 나눠야 합니다"
    most = LINE_MOST[target]
    if long := [len(line) for line in lines if len(line) > most]:
        return f"한 줄은 {most}자까지인데 {max(long)}자입니다"
    return None


def breaks(text: str, target: Language) -> list[list[str]]:
    """두 줄로 나눌 수 있는 모든 자리."""
    words = text.split()
    pairs = [
        [" ".join(words[:at]), " ".join(words[at:])] for at in range(1, len(words))
    ]
    fit = [pair for pair in pairs if check_lines(pair, target) is None]
    # "이제"처럼 짧은 말만 홀로 남는 자리는 다른 자리가 없을 때만 쓴다
    return [pair for pair in fit if min(map(len, pair)) > ALONE] or fit


def plain_issue(text: str) -> str:
    """번호 옆의 대괄호 안에 한 줄로 들어가게 한다."""
    text = " ".join(text.replace("[", "(").replace("]", ")").split())
    return text if len(text) <= ISSUE_MOST else text[: ISSUE_MOST - 1] + "…"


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
        if len(batch) >= BATCH_ENOUGH and batch[-1].text.endswith(_SENTENCE_END):
            full = True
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


def spoken(seconds: float) -> str:
    """'1시간 5분'처럼 읽는 길이."""
    minutes = max(1, round(seconds / 60))
    hours, rest = divmod(minutes, 60)
    return " ".join(p for p in (hours and f"{hours}시간", rest and f"{rest}분") if p)
