"""노트북에서 음성을 받아쓰고 화자를 나눈다. 소리는 밖으로 나가지 않는다.

받아쓰기는 Cohere Transcribe 2, 화자 구분은 pyannote community-1 (CC-BY-4.0)을 쓴다.
무거운 패키지라 --group speech로 따로 깔고, 쓸 때만 불러온다.
"""

import gc
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from globee.core.errors import RejectedError

log = logging.getLogger(__name__)
ASR_MODEL = "CohereLabs/cohere-transcribe-2.0"
SPEAKER_MODEL = "pyannote/speaker-diarization-community-1"


class SpeechUnavailable(RejectedError):
    """음성 인식을 시작할 수 없다. 문구를 사용자에게 그대로 보여 준다."""


class Word(BaseModel):
    text: str
    start: float  # 초
    end: float


class Turn(BaseModel):
    """누가 언제 말했는지."""

    speaker: int  # 먼저 말한 순서대로 1, 2, 3
    start: float
    end: float


@dataclass
class Heard:
    duration: float
    words: list[Word]
    turns: list[Turn]  # 화자를 구분하지 못했으면 비어 있다


class Speech(Protocol):
    def listen(self, wav: Path) -> Heard: ...


RATE = 16000
WINDOW = 180  # 초. 한 번에 넣는 길이. 길면 그래픽카드 메모리가 모자란다
SEARCH = 20  # 초. 창 끝에서 이만큼 안의 가장 조용한 곳을 자른다


class LocalSpeech:
    """두 모델을 함께 올리지 않는다. 8GB 그래픽카드에서도 돌게 차례로 쓴다."""

    def __init__(self, token: str) -> None:
        self.token = token

    def listen(self, wav: Path) -> Heard:
        try:
            import soundfile
            import torch
        except ImportError:
            raise SpeechUnavailable(
                "음성 인식 패키지가 없어요. --group speech로 켜 주세요"
            ) from None
        audio, rate = soundfile.read(str(wav), dtype="float32")
        if rate != RATE or audio.ndim != 1:
            raise SpeechUnavailable("16kHz 모노 WAV만 받아요")
        try:
            words = self._transcribe(audio)
            _free(torch)
            turns = self._speakers(audio, torch) if words else []
        except torch.cuda.OutOfMemoryError:
            raise SpeechUnavailable(
                "그래픽카드 메모리가 모자라요. 다른 프로그램을 닫고 다시 해 주세요"
            ) from None
        finally:
            _free(torch)
        return Heard(len(audio) / RATE, words, turns)

    def _transcribe(self, audio: Any) -> list[Word]:
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

        device = "cuda" if torch.cuda.is_available() else "cpu"
        try:
            processor: Any = AutoProcessor.from_pretrained(ASR_MODEL)
            model: Any = AutoModelForSpeechSeq2Seq.from_pretrained(
                ASR_MODEL,
                dtype=torch.bfloat16 if device == "cuda" else torch.float32,
                use_kernels=False,  # 켜면 다른 저장소의 코드를 받아 실행하고, 윈도우에서는 멈춘다
            ).to(device)
        except OSError:
            raise SpeechUnavailable("받아쓰기 모델을 내려받지 못했어요") from None
        words: list[Word] = []
        for start, end in windows(audio):
            part = audio[start:end]
            if float(abs(part).max()) < 1e-4:  # 소리가 없는 곳에서 말을 지어내지 않게
                continue
            inputs = processor.apply_transcription_request(
                part, language=None, transcript_mode="verbatim"
            ).to(model.device, dtype=model.dtype)
            with torch.inference_mode():
                out = model.generate(**inputs, return_alignment_logits=True)
            index = inputs.get("audio_chunk_index")
            texts = processor.decode(
                out.sequences, skip_special_tokens=True, audio_chunk_index=index
            )
            found = processor.align_word_timestamps(
                texts,
                out.alignment_logits,
                inputs["attention_mask"],
                language=[_language(text) for text in texts],
                audio_chunk_index=index,
            )
            shift = start / RATE
            for chunk in found[0]["chunks"]:
                a, b = chunk["timestamp"]
                words.append(
                    Word(text=chunk["text"].strip(), start=a + shift, end=b + shift)
                )
        return words

    def _speakers(self, audio: Any, torch: Any) -> list[Turn]:
        """화자 구분이 안 돼도 받아쓴 글은 쓸모가 있어서 멈추지 않는다."""
        try:
            from pyannote.audio import Pipeline

            pipeline: Any = Pipeline.from_pretrained(SPEAKER_MODEL, token=self.token)
            if torch.cuda.is_available():
                pipeline.to(torch.device("cuda"))
            wave = torch.from_numpy(audio).unsqueeze(0)
            found = pipeline({"waveform": wave, "sample_rate": RATE})
            numbers: dict[str, int] = {}
            return [
                Turn(
                    speaker=numbers.setdefault(who, len(numbers) + 1),
                    start=turn.start,
                    end=turn.end,
                )
                for turn, who in found.exclusive_speaker_diarization
            ]
        except Exception as error:
            log.error("화자를 구분하지 못함 (%s)", type(error).__name__)
            return []


def _language(text: str) -> str:
    """단어를 띄어쓰기로 나누는 말이라고 알려 주는 데 쓴다."""
    return "ko" if re.search("[가-힣]", text) else "en"


def windows(audio: Any) -> list[tuple[int, int]]:
    """긴 소리를 말이 끊기는 곳에서 나눈 (시작, 끝). 빠지거나 겹치는 곳이 없다."""
    found, start, step = [], 0, RATE // 5
    while len(audio) - start > WINDOW * RATE:
        end = start + WINDOW * RATE
        spots = range(end - SEARCH * RATE, end, step)
        cut = min(spots, key=lambda at: float(abs(audio[at : at + step]).mean()))
        cut += step // 2
        found.append((start, cut))
        start = cut
    return [*found, (start, len(audio))]


def _free(torch: Any) -> None:
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def open_speech() -> Speech:
    token = os.environ.get("HF_TOKEN", "").strip()
    if not token.startswith("hf_"):
        # 윈도우 환경 변수에 같은 이름이 있으면 .env보다 먼저 쓰인다
        log.warning("HF_TOKEN이 없거나 틀려서 화자를 구분하지 못합니다")
    return LocalSpeech(token)
