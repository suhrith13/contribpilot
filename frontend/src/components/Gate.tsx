import { useState } from "react";
import { post } from "../api";
import DiffView from "./DiffView";

type Waiting = Record<string, any>;

export default function Gate({ id, waiting, isOwner, onDone }: { id: number; waiting: Waiting; isOwner: boolean; onDone: () => void }) {
  const [feedback, setFeedback] = useState("");
  const [title, setTitle] = useState(waiting.title ?? "");
  const [body, setBody] = useState(waiting.body ?? "");
  const [reply, setReply] = useState(waiting.reply ?? "");
  const [error, setError] = useState("");

  async function decide(action: string) {
    try {
      await post(`/contributions/${id}/decision`, { action, feedback, title, body, reply });
      onDone();
    } catch (failure) {
      setError((failure as Error).message);
    }
  }

  if (waiting.type === "wait_tests") return <div className="card waiting">Running the project's tests in the sandbox...</div>;
  if (waiting.type === "wait_review") return <div className="card waiting">PR #{waiting.pr_number} is open. Waiting for maintainer review (checked every 30 minutes).</div>;

  const feedbackBox = isOwner && (
    <textarea placeholder="Feedback or instructions (optional)" value={feedback} onChange={(event) => setFeedback(event.target.value)} />
  );

  return (
    <div className="card gate">
      {waiting.type === "approve_plan" && (
        <>
          <h2>Gate 1: approve the plan</h2>
          {waiting.warning && <p className="error">{waiting.warning} ({waiting.plan.confidence})</p>}
          <p>{waiting.plan.summary}</p>
          <p className="muted">Files: {waiting.plan.files_to_change.join(", ")}</p>
          <ol>{waiting.plan.steps.map((text: string) => <li key={text}>{text}</li>)}</ol>
          <p className="muted">Testing: {waiting.plan.test_strategy}</p>
          {feedbackBox}
          {isOwner && (
            <div className="row">
              <button onClick={() => decide("approve")}>Approve</button>
              <button className="secondary" onClick={() => decide("revise")}>Revise with feedback</button>
              <button className="danger" onClick={() => decide("reject")}>Reject</button>
            </div>
          )}
        </>
      )}

      {waiting.type === "approve_pr" && (
        <>
          <h2>Gate 2: {waiting.mode === "new" ? "open the pull request" : "update the pull request"}</h2>
          {waiting.problems?.length > 0 && <p className="error">Reviewer concerns: {waiting.problems.join("; ")}</p>}
          <p className="muted">Tests: {waiting.test_result?.passed ? "passed" : "not run for this step"}</p>
          {waiting.mode === "new" && (
            <>
              <input value={title} onChange={(event) => setTitle(event.target.value)} disabled={!isOwner} />
              <textarea value={body} onChange={(event) => setBody(event.target.value)} rows={6} disabled={!isOwner} />
            </>
          )}
          {waiting.reply !== "" && <textarea value={reply} onChange={(event) => setReply(event.target.value)} rows={3} disabled={!isOwner} />}
          <DiffView diff={waiting.diff} />
          {feedbackBox}
          {isOwner && (
            <div className="row">
              <button onClick={() => decide("approve")}>Approve and post to GitHub</button>
              <button className="secondary" onClick={() => decide("changes")}>Request code changes</button>
              <button className="danger" onClick={() => decide("reject")}>Reject</button>
            </div>
          )}
        </>
      )}

      {waiting.type === "escalation" && (
        <>
          <h2>Needs your decision</h2>
          <p className="error">{waiting.reason}</p>
          {feedbackBox}
          {isOwner && (
            <div className="row">
              <button onClick={() => decide("continue")}>Continue</button>
              <button className="danger" onClick={() => decide("stop")}>Stop</button>
            </div>
          )}
        </>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}
