from contextlib import contextmanager
import tempfile
from pathlib import Path
from typing import Generator

from music21 import converter, tempo, meter


def load_score(file_path):
    return converter.parse(file_path)


@contextmanager
def temporary_musicxml_path(suffix: str) -> Generator[Path, None, None]:
    with tempfile.TemporaryDirectory() as directory:
        with tempfile.NamedTemporaryFile(
            suffix=suffix,
            dir=directory,
        ) as temporary_file:
            path = Path(temporary_file.name)
        yield path


def analyze_score(score):
    try:
        key = str(score.analyze("key"))
    except Exception:
        key = "Unknown"

    time_signatures = score.recurse().getElementsByClass(
        meter.TimeSignature
    )
    tempos = score.recurse().getElementsByClass(
        tempo.MetronomeMark
    )

    return {
        "key": key,
        "time_signature": (
            time_signatures[0].ratioString if time_signatures else "Unknown"
        ),
        "tempo": (
            str(tempos[0].number) if tempos else "Unknown"
        ),
        "parts": len(score.parts),
    }
