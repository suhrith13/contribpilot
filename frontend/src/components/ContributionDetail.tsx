import { usePolling } from "../usePolling";
import DiffView from "./DiffView";
import Gate from "./Gate";

type Detail = {
  contribution: Record<string, any>;
  waiting: Record<string, any> | null;
  state: Record<string, any>;
  audit: { id: number; actor: string; action: string; created_at: string }[];
  llm: { calls: number; input_tokens: number; output_tokens: number; cost_usd: number; avg_latency_ms: number };
};

export default function ContributionDetail({ id, isOwner }: { id: number; isOwner: boolean }) {
  const { data, error, refresh } = usePolling<Detail>(`/contributions/${id}`);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading...</p>;
  const { contribution, waiting, state, audit, llm } = data;
  const prUrl = contribution.pr_number ? `https://github.com/${contribution.repo}/pull/${contribution.pr_number}` : null;

  return (
    <div>
      <h2>
        {contribution.repo}#{contribution.issue_number} <span className={`badge ${contribution.status}`}>{contribution.status}</span>
      </h2>
      <p>{contribution.title}</p>
      {prUrl && (
        <p>
          <a href={prUrl} target="_blank" rel="noreferrer">Pull request #{contribution.pr_number}</a>
        </p>
      )}
      <p className="muted">
        {llm.calls} LLM calls, {llm.input_tokens + llm.output_tokens} tokens, avg {llm.avg_latency_ms} ms, ${Number(llm.cost_usd).toFixed(4)} paid-tier equivalent
      </p>

      {waiting && <Gate key={JSON.stringify(waiting)} id={id} waiting={waiting} isOwner={isOwner} onDone={refresh} />}

      {state.plan && (
        <div className="card">
          <h3>Plan</h3>
          <p>{state.plan.summary}</p>
        </div>
      )}
      {state.diff && !waiting?.diff && (
        <div className="card">
          <h3>Latest change</h3>
          <DiffView diff={state.diff} />
        </div>
      )}
      {state.test_result && (
        <div className="card">
          <h3>Tests: {state.test_result.passed ? "passed" : "failed"}</h3>
          <pre className="output">{state.test_result.output}</pre>
        </div>
      )}
      {state.thread_summary && (
        <div className="card">
          <h3>Review memory (compacted)</h3>
          <p>{state.thread_summary.summary}</p>
        </div>
      )}
      <div className="card">
        <h3>History</h3>
        {audit.map((entry) => (
          <div key={entry.id} className="muted">
            {new Date(entry.created_at).toLocaleString()} - {entry.actor}: {entry.action}
          </div>
        ))}
      </div>
    </div>
  );
}
