import tempfile
from collections import Counter
from copy import deepcopy
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from music21 import layout, stream
from pydantic import BaseModel, Field

from api.scores import read_musicxml, safe_musicxml_filename
from editor.parts.extract import extract_part
from editor.parts.instrument import get_instrument_info
from services.music_service import analyze_score, load_score
from services.project_store import (
    ProjectHasNoUndoError,
    ProjectRevisionConflictError,
    ProjectSnapshotCleanupError,
    ProjectStore,
)
from services.score_renderer import render_musicxml
from services.score_transpose_service import (
    MusicXMLTranspositionError,
    transpose_musicxml,
)

router = APIRouter()
project_store = ProjectStore()


class TransposeRequest(BaseModel):
    target_key: str = Field(min_length=1, max_length=8)
    expected_revision: int | None = Field(default=None, ge=1)


class UndoRequest(BaseModel):
    expected_revision: int | None = Field(default=None, ge=1)


def _analyze_musicxml(content: bytes, filename: str) -> dict:
    suffix = Path(filename).suffix
    with tempfile.NamedTemporaryFile(suffix=suffix) as temporary_file:
        temporary_file.write(content)
        temporary_file.flush()
        return analyze_score(load_score(temporary_file.name))


def _get_part_groups(score: stream.Score) -> list[list[int]]:
    groups_by_source: dict[str, list[int]] = {}
    for index, part in enumerate(score.parts):
        part_id = str(part.id or "")
        source_id, separator, staff_number = part_id.rpartition("-Staff")
        group_id = (
            source_id
            if separator and staff_number.isdigit()
            else f"part-{index}"
        )
        groups_by_source.setdefault(group_id, []).append(index)

    return list(groups_by_source.values())


def _get_project_parts(content: bytes, filename: str) -> list[dict]:
    suffix = Path(filename).suffix
    with tempfile.NamedTemporaryFile(suffix=suffix) as temporary_file:
        temporary_file.write(content)
        temporary_file.flush()
        score = load_score(temporary_file.name)

    instrument_info = get_instrument_info(score)
    part_groups = _get_part_groups(score)
    group_names = [
        instrument_info[indices[0]].name
        for indices in part_groups
    ]
    name_counts = Counter(name.casefold() for name in group_names)
    name_occurrences = Counter()
    parts = []

    for indices, name in zip(part_groups, group_names):
        normalized_name = name.casefold()
        name_occurrences[normalized_name] += 1
        display_name = name
        if name_counts[normalized_name] > 1:
            display_name = f"{display_name} {name_occurrences[normalized_name]}"

        parts.append({
            "index": indices[0],
            "part_indices": indices,
            "part_id": instrument_info[indices[0]].part_id,
            "name": display_name,
        })

    return parts


def _extract_project_part(
    content: bytes,
    filename: str,
    part_index: int,
) -> bytes:
    suffix = Path(filename).suffix
    with tempfile.NamedTemporaryFile(suffix=suffix) as source_file:
        source_file.write(content)
        source_file.flush()
        score = load_score(source_file.name)

    try:
        part_indices = next(
            indices
            for indices in _get_part_groups(score)
            if part_index in indices
        )
        selected_parts = [
            extract_part(score, index)
            for index in part_indices
        ]
    except IndexError as error:
        raise HTTPException(404, str(error)) from error
    except StopIteration as error:
        raise HTTPException(404, f"Part index {part_index} is out of range") from error

    with tempfile.TemporaryDirectory() as temporary_directory:
        part_path = Path(temporary_directory) / "part.musicxml"
        selected_score = stream.Score()
        for part in selected_parts:
            selected_score.insert(0, part)

        selected_part_ids = {
            id(score.parts[index])
            for index in part_indices
        }
        source_group = next(
            (
                group
                for group in score.recurse().getElementsByClass(
                    layout.StaffGroup
                )
                if {
                    id(member)
                    for member in group.getSpannedElements()
                } == selected_part_ids
            ),
            None,
        )
        if source_group is not None:
            selected_score.insert(
                0,
                layout.StaffGroup(
                    *selected_parts,
                    name=source_group.name,
                    abbreviation=source_group.abbreviation,
                    symbol=source_group.symbol,
                    barTogether=source_group.barTogether,
                ),
            )

        selected_score.write("musicxml", fp=str(part_path))
        return part_path.read_bytes()


def _render_score_data(content: bytes, filename: str) -> dict:
    try:
        pages, midi_base64, timeline = render_musicxml(content)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        raise HTTPException(500, "Failed to render project") from error

    analysis = None
    analysis_error = None
    try:
        analysis = _analyze_musicxml(content, filename)
    except Exception:
        analysis_error = "Failed to analyze score"

    return {
        "score": {
            "filename": filename,
            "page_count": len(pages),
            "pages": pages,
            "midi_base64": midi_base64,
            "timeline": timeline,
            "parts": _get_project_parts(content, filename),
        },
        "analysis": analysis,
        "analysis_error": analysis_error,
    }


def _project_summary(project: dict) -> dict:
    project_summary = {
        key: project[key]
        for key in (
            "id",
            "name",
            "source_filename",
            "created_at",
            "updated_at",
            "current_revision",
        )
    }
    project_summary["can_undo"] = bool(project["can_undo"])
    return project_summary


def _project_response(project: dict, score_data: dict) -> dict:
    return {
        "project": _project_summary(project),
        **score_data,
    }


def _build_response(project: dict, content: bytes) -> dict:
    score_data = _render_score_data(content, project["source_filename"])
    return _project_response(project, score_data)


@router.get("/projects")
def list_projects():
    return {"projects": project_store.list_projects()}


@router.post("/projects")
async def create_project(file: UploadFile = File(...)):
    content = await read_musicxml(file)
    filename = safe_musicxml_filename(file.filename)

    return _create_project_from_musicxml(content, filename)


def _create_project_from_musicxml(content: bytes, filename: str) -> dict:
    try:
        pages, midi_base64, timeline = render_musicxml(content)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        raise HTTPException(500, "Failed to render score") from error

    try:
        analysis = _analyze_musicxml(content, filename)
        analysis_error = None
    except Exception:
        analysis = None
        analysis_error = "Failed to analyze score"

    parts = _get_project_parts(content, filename)
    title = Path(filename).stem.strip() or "Untitled score"
    project = project_store.create_project(title, filename, content)
    return {
        "project": _project_summary(project),
        "score": {
            "filename": filename,
            "page_count": len(pages),
            "pages": pages,
            "midi_base64": midi_base64,
            "timeline": timeline,
            "parts": parts,
        },
        "analysis": analysis,
        "analysis_error": analysis_error,
    }


@router.get("/projects/{project_id}/parts/{part_index}/render")
def render_project_part(project_id: str, part_index: int):
    project = project_store.get_project(project_id)
    if project is None:
        raise HTTPException(404, "Project not found")

    try:
        content = project_store.read_musicxml(project_id)
    except (OSError, ValueError) as error:
        raise HTTPException(500, "Could not read project MusicXML") from error

    if content is None:
        raise HTTPException(404, "Project not found")

    try:
        part_content = _extract_project_part(
            content,
            project["source_filename"],
            part_index,
        )
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(400, "Could not extract score part") from error

    return _render_score_data(part_content, project["source_filename"])


@router.get("/projects/{project_id}")
async def get_project(project_id: str):
    project = project_store.get_project(project_id)
    if project is None:
        raise HTTPException(404, "Project not found")

    try:
        content = project_store.read_musicxml(project_id)
    except (OSError, ValueError) as error:
        raise HTTPException(500, "Could not read project MusicXML") from error

    if content is None:
        raise HTTPException(404, "Project not found")
    return _build_response(project, content)


@router.post("/projects/{project_id}/transpose")
def transpose_project(project_id: str, request: TransposeRequest):
    project = project_store.get_project(project_id)
    if project is None:
        raise HTTPException(404, "Project not found")

    expected_revision = request.expected_revision

    if (
        expected_revision is not None
        and expected_revision != project["current_revision"]
    ):
        raise HTTPException(
            409,
            f"Project is at revision {project['current_revision']}; reload it "
            "before transposing",
        )
    expected_revision = project["current_revision"]

    try:
        content = project_store.read_musicxml(project_id)
    except (OSError, ValueError) as error:
        raise HTTPException(500, "Could not read project MusicXML") from error

    if content is None:
        raise HTTPException(404, "Project not found")

    try:
        transposed_content = transpose_musicxml(
            content,
            project["source_filename"],
            request.target_key,
        )
    except MusicXMLTranspositionError as error:
        raise HTTPException(400, f"Could not transpose score: {error}") from error
    except OSError as error:
        raise HTTPException(500, "Could not write transposed MusicXML") from error

    score_data = _render_score_data(
        transposed_content,
        project["source_filename"],
    )
    try:
        updated_project = project_store.add_revision(
            project_id,
            transposed_content,
            expected_revision,
        )
    except ProjectRevisionConflictError as error:
        raise HTTPException(
            409,
            f"{error}. Reload the project before transposing again.",
        ) from error
    except (OSError, ValueError) as error:
        raise HTTPException(500, "Could not save score revision") from error

    if updated_project is None:
        raise HTTPException(404, "Project not found")
    return _project_response(updated_project, score_data)


@router.post("/projects/{project_id}/undo")
def undo_project(
    project_id: str,
    request: UndoRequest | None = None,
):
    project = project_store.get_project(project_id)
    if project is None:
        raise HTTPException(404, "Project not found")

    expected_revision = (
        request.expected_revision
        if request and request.expected_revision is not None
        else project["current_revision"]
    )
    if expected_revision != project["current_revision"]:
        raise HTTPException(
            409,
            f"Project is at revision {project['current_revision']}; reload it "
            "before undoing",
        )

    try:
        previous_content = project_store.get_undo_content(
            project_id,
            expected_revision,
        )
    except ProjectRevisionConflictError as error:
        raise HTTPException(
            409,
            f"{error}. Reload the project before undoing again.",
        ) from error
    except (OSError, ValueError, RuntimeError) as error:
        raise HTTPException(500, "Could not read previous score revision") from error

    if previous_content is None:
        raise HTTPException(409, "There is no previous revision to undo")

    score_data = _render_score_data(
        previous_content,
        project["source_filename"],
    )
    try:
        updated_project = project_store.undo_revision(
            project_id,
            expected_revision,
        )
    except ProjectHasNoUndoError as error:
        raise HTTPException(409, str(error)) from error
    except ProjectRevisionConflictError as error:
        raise HTTPException(
            409,
            f"{error}. Reload the project before undoing again.",
        ) from error
    except (OSError, ValueError, RuntimeError) as error:
        raise HTTPException(500, "Could not save undo revision") from error

    if updated_project is None:
        raise HTTPException(404, "Project not found")
    return _project_response(updated_project, score_data)


@router.get("/projects/{project_id}/export")
def export_project(project_id: str):
    project = project_store.get_project(project_id)
    if project is None:
        raise HTTPException(404, "Project not found")

    try:
        snapshot_path = project_store.get_musicxml_path(project_id)
    except ValueError as error:
        raise HTTPException(500, "Invalid project MusicXML path") from error

    if snapshot_path is None or not snapshot_path.is_file():
        raise HTTPException(404, "Project MusicXML not found")

    return FileResponse(
        snapshot_path,
        media_type="application/vnd.recordare.musicxml+xml",
        filename=project["source_filename"],
    )


@router.delete("/projects/{project_id}")
def delete_project(project_id: str):
    try:
        deleted = project_store.delete_project(project_id)
    except ProjectSnapshotCleanupError as error:
        raise HTTPException(500, str(error)) from error
    except (OSError, ValueError) as error:
        raise HTTPException(500, "Could not delete project") from error

    if not deleted:
        raise HTTPException(404, "Project not found")
    return {"deleted": True}
