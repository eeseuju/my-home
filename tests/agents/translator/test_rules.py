from globee.adapters.speech import RATE, SEARCH, WINDOW, Turn, Word, windows
from globee.agents.translator import find_links, rules
from globee.agents.translator.schema import (
    Segment,
    Transcript,
    TranslatedSegment,
    TranslationBatch,
)


def word(text, start, end):
    return Word(text=text, start=start, end=end)


def segment(id_, text, start=0.0, end=1.0):
    return Segment(id=id_, start=start, end=end, speaker=1, text=text, words=[])


def transcript(*segments):
    return Transcript(source_file="a.mp4", duration=10, segments=list(segments))


def test_segments_split_on_speaker_and_pause_and_keep_every_word():
    words = [
        word("안녕하세요", 0, 1),
        word("네", 1.1, 1.4),
        word("그럼", 3.5, 4),
        word("시작", 4.1, 5),
    ]
    turns = [Turn(speaker=1, start=0, end=1.05), Turn(speaker=2, start=1.05, end=6)]
    found = rules.make_segments(words, turns)
    assert [(s.id, s.speaker, s.text) for s in found] == [
        (1, 1, "안녕하세요"),
        (2, 2, "네"),
        (3, 2, "그럼 시작"),
    ]
    assert [w for s in found for w in s.words] == words


def test_segments_without_speakers():
    found = rules.make_segments([word("a", 0, 1), word("b", 1, 2)], [])
    assert [(s.speaker, s.text) for s in found] == [(None, "a b")]


def test_language_of():
    assert rules.language_of("이번 marketing campaign 예산이요") == "ko"
    assert rules.language_of("Thank you") == "en"
    assert rules.language_of("2027. 12") is None


def test_one_language_goes_to_the_other_even_if_chosen():
    korean = transcript(segment(1, "안녕하세요"))
    assert rules.targets_for(korean, "") == ["en"]
    assert rules.targets_for(korean, "ko") == ["en"]
    assert rules.targets_for(transcript(segment(1, "Hello")), "") == ["ko"]


def test_mixed_follows_the_answer():
    mixed = transcript(segment(1, "안녕하세요"), segment(2, "Hello", 1, 2))
    assert rules.languages(mixed) == ("ko", True)
    assert rules.targets_for(mixed, "ko") == ["ko"]
    assert rules.targets_for(mixed, "ko,en") == ["ko", "en"]
    assert [s.id for s in rules.to_translate(mixed.segments, "ko")] == [2]


def test_batches_keep_everything_in_order():
    many = [segment(n, "가" * 400) for n in range(1, 40)]
    found = list(rules.batches(many))
    assert [s for batch in found for s in batch] == many
    assert all(sum(len(s.text) for s in b) <= rules.BATCH_CHARS for b in found)


def test_check_batch_catches_missing_repeated_and_empty():
    sent = [segment(1, "가"), segment(2, "나")]

    def got(*pairs):
        return TranslationBatch(
            segments=[TranslatedSegment(id=i, text=t, note=None) for i, t in pairs]
        )

    assert rules.check_batch(sent, got((1, "a"), (2, "b"))) is None
    assert rules.check_batch(sent, got((1, "a")))
    assert rules.check_batch(sent, got((1, "a"), (1, "b")))
    assert rules.check_batch(sent, got((1, "a"), (2, " ")))


def test_links_only_from_drive_and_dropbox():
    text = (
        '<a href="https://drive.google.com/file/d/abcdefghijk123/view?usp=x&amp;y=1">'
        " https://drive.google.com/open?id=abcdefghijk123"
        " https://www.dropbox.com/scl/fi/aa/a.mp4?rlkey=k&dl=0"
        " https://drive.google.com.evil.com/file/d/abcdefghijk123"
        " https://we.tl/t-abc http://www.dropbox.com/s/a/b.mp4"
    )
    hosts = [url.split("/")[2] for url in find_links(text).values()]
    assert hosts == ["drive.google.com", "www.dropbox.com"]


def test_clock_and_length():
    assert rules.clock(3723.9) == "01:02:03"
    assert rules.spoken(20) == "1분"
    assert rules.spoken(3900) == "1시간 5분"
    assert rules.spoken(3600) == "1시간"


class Sound(list):
    """numpy 없이 windows를 시험할 만큼만 흉내 낸다."""

    def __getitem__(self, key):
        got = super().__getitem__(key)
        return Sound(got) if isinstance(key, slice) else got

    def __abs__(self):
        return Sound(abs(x) for x in self)

    def mean(self):
        return sum(self) / len(self)


def test_windows_cut_at_the_quiet_spot(monkeypatch):
    monkeypatch.setattr("globee.adapters.speech.RATE", 10)
    sound = Sound([1.0] * (WINDOW + 60) * 10)
    quiet = (WINDOW - SEARCH // 2) * 10
    sound[quiet : quiet + 4] = [0.0] * 4
    found = windows(sound)
    assert found[0][0] == 0 and found[-1][1] == len(sound)
    assert all(a[1] == b[0] for a, b in zip(found, found[1:], strict=False))
    assert quiet <= found[0][1] <= quiet + 4
    assert RATE == 16000
