"""ffmpeg로 영상과 음성에서 16kHz 모노 WAV를 뽑는다. ffmpeg가 깔려 있어야 한다."""

import subprocess
from pathlib import Path

from globee.core.errors import RejectedError

RATE = 16000
# 고객 파일이 다른 파일이나 주소를 가리키는 재생 목록이면 열지 않는다
_SAFE = (
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,mp4,matroska,webm,mp3,wav,w64,ogg,flac,aac,avi,asf,mpeg,mpegts,amr,aiff",
)


class NotMedia(RejectedError):
    """소리를 꺼낼 수 없는 파일이다."""


def extract_audio(source: Path, to: Path) -> None:
    part = to.with_name(to.name + ".part")
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", *_SAFE]
    command += ["-i", str(source.resolve()), "-map", "0:a:0", "-vn"]
    command += ["-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", "-f", "wav"]
    try:
        done = subprocess.run([*command, str(part.resolve())], capture_output=True)
    except FileNotFoundError:
        raise RejectedError("ffmpeg가 없습니다") from None
    if done.returncode or part.stat().st_size <= 44:  # WAV 머리글만 있다
        part.unlink(missing_ok=True)
        raise NotMedia("소리를 꺼낼 수 없는 파일입니다")
    part.replace(to)
