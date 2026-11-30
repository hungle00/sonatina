import { useRef, useState } from "react";

import ScoreViewer from "./ScoreViewer";
import LoadingSpinner from "./LoadingSpinner";
import {
    projectExportUrl,
    renderProjectPart,
} from "../services/scoreApi";

export default function ProjectDetail({
    project,
    score,
    parts,
    analysis,
    analysisError,
    isDeletingProject,
    isTransposing,
    transposeError,
    isUndoing,
    undoError,
    deleteError,
    onDelete,
    onTranspose,
    onUndo,
}) {
    const [selectedPart, setSelectedPart] = useState("full");
    const [partScore, setPartScore] = useState(null);
    const [isLoadingPart, setIsLoadingPart] = useState(false);
    const [partError, setPartError] = useState("");
    const partRequestId = useRef(0);

    async function handlePartChange(event) {
        const value = event.target.value;
        const requestId = ++partRequestId.current;
        setSelectedPart(value);
        setPartScore(null);
        setPartError("");

        if (value === "full") {
            setIsLoadingPart(false);
            return;
        }

        setIsLoadingPart(true);
        try {
            const result = await renderProjectPart(project.id, value);
            if (requestId === partRequestId.current) {
                setPartScore(result.score);
            }
        } catch (requestError) {
            if (requestId === partRequestId.current) {
                setPartError(requestError.message);
            }
        } finally {
            if (requestId === partRequestId.current) {
                setIsLoadingPart(false);
            }
        }
    }

    const displayedScore = partScore || score;

    return (
        <section className="detail-page">
            <div className="detail-heading">
                <div>
                    <div className="detail-title-row">
                        <h1>{project.name}</h1>
                        <span className="revision-badge">
                            Revision {project.current_revision}
                        </span>
                    </div>
                    <p className="detail-filename">{project.source_filename}</p>
                </div>
                <div className="detail-actions">
                    <a
                        className="btn-primary export-button"
                        href={projectExportUrl(project.id)}
                    >
                        <span aria-hidden="true">↓</span>
                        Export MusicXML
                    </a>
                    <button
                        className="btn-danger delete-project-button"
                        disabled={isDeletingProject}
                        onClick={onDelete}
                    >
                        <svg
                            aria-hidden="true"
                            viewBox="0 0 24 24"
                            fill="none"
                        >
                            <path d="M4 7h16" />
                            <path d="M10 11v6M14 11v6" />
                            <path d="m6 7 1 13h10l1-13M9 7V4h6v3" />
                        </svg>
                        {isDeletingProject ? (
                            <LoadingSpinner label="Deleting..." />
                        ) : (
                            "Delete"
                        )}
                    </button>
                </div>
            </div>
            {deleteError && (
                <p className="error-message" role="alert">{deleteError}</p>
            )}
            <section className="score-section">
                {parts.length > 1 && (
                    <div className="part-selector">
                        <label htmlFor="score-part">Score view</label>
                        <select
                            id="score-part"
                            value={selectedPart}
                            onChange={handlePartChange}
                        >
                            <option value="full">Full score</option>
                            {parts.map(part => (
                                <option
                                    key={part.index}
                                    value={part.index}
                                >
                                    {part.name}
                                </option>
                            ))}
                        </select>
                        {isLoadingPart && (
                            <span role="status">Loading part...</span>
                        )}
                        {partError && (
                            <span className="part-error" role="alert">
                                {partError}
                            </span>
                        )}
                    </div>
                )}
                <ScoreViewer
                    key={`${project.id}-${project.current_revision}`}
                    pages={displayedScore.pages}
                    midiBase64={displayedScore.midi_base64}
                    timeline={displayedScore.timeline}
                    analysis={analysis}
                    analysisError={analysisError}
                    isTransposing={isTransposing}
                    transposeError={transposeError}
                    onTranspose={onTranspose}
                    canUndo={project.can_undo}
                    isUndoing={isUndoing}
                    undoError={undoError}
                    onUndo={onUndo}
                />
            </section>
        </section>
    );
}
