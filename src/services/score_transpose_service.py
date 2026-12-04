import re
from pathlib import Path

from music21.exceptions21 import Music21Exception

from editor.score.transpose import transpose_to_key
from services.music_service import load_score, temporary_musicxml_path


class MusicXMLTranspositionError(Exception):
    pass


def _is_temporary_movement_name(
    movement_name: str | None,
    current_temp_name: str,
    source_suffix: str,
) -> bool:
    if movement_name == current_temp_name:
        return True

    return bool(
        re.fullmatch(
            rf"tmp[A-Za-z0-9]{{8}}{re.escape(source_suffix)}",
            movement_name or "",
            re.IGNORECASE,
        )
    )


def transpose_musicxml(
    content: bytes,
    source_filename: str,
    target_key: str,
) -> bytes:
    suffix = Path(source_filename).suffix

    try:
        with temporary_musicxml_path(suffix) as source_path:
            source_path.write_bytes(content)
            score = load_score(str(source_path))
            if (
                score.metadata
                and _is_temporary_movement_name(
                    score.metadata.movementName,
                    source_path.name,
                    suffix,
                )
            ):
                score.metadata.movementName = None

            transposed_score = transpose_to_key(score, target_key)
            with temporary_musicxml_path(suffix) as output_path:
                transposed_score.write("musicxml", fp=str(output_path))
                return output_path.read_bytes()
    except (Music21Exception, TypeError, ValueError) as error:
        raise MusicXMLTranspositionError(str(error)) from error
