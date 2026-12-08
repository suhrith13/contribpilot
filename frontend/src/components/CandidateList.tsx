import { useState } from "react";
import { post } from "../api";
import { usePolling } from "../usePolling";

type Candidate = { id: number; repo: string; issue_number: number; title: string; url: string; score: number };

export default function CandidateList({ isOwner, onStarted }: { isOwner: boolean; onStarted: (id: number) => void }) {
  const { data, refresh } = usePolling<Candidate[]>("/candidates", 15000);
  const [error, setError] = useState("");

  async function start(candidate: Candidate) {
    try {
      const result = await post<{ contribution_id: number }>(`/candidates/${candidate.id}/start`);
      onStarted(result.contribution_id);
      refresh();
    } catch (failure) {
      setError((failure as Error).message);
    }
  }

  return (
    <div className="card">
      <h2>Candidate issues</h2>
      {error && <p className="error">{error}</p>}
      {data?.length === 0 && <p className="muted">None yet. Run the Scout.</p>}
      {data?.map((candidate) => (
        <div key={candidate.id} className="item">
          <a href={candidate.url} target="_blank" rel="noreferrer">
            {candidate.repo}#{candidate.issue_number}
          </a>
          <div>{candidate.title}</div>
          <div className="row">
            <span className="muted">fit {candidate.score.toFixed(2)}</span>
            {isOwner && <button onClick={() => start(candidate)}>Start</button>}
          </div>
        </div>
      ))}
    </div>
  );
}
