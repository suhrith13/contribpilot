import { useEffect, useState } from "react";
import { api, post, saveTokenFromUrl, signIn, signOut, signedIn } from "./api";
import CandidateList from "./components/CandidateList";
import ContributionDetail from "./components/ContributionDetail";
import ContributionList from "./components/ContributionList";
import Metrics from "./components/Metrics";

saveTokenFromUrl();

type User = { login: string; role: "owner" | "viewer" };

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (signedIn()) api<User>("/me").then(setUser).catch(() => setUser(null));
  }, []);

  if (!signedIn()) {
    return (
      <main className="center">
        <h1>ContribPilot</h1>
        <p>An open-source contribution assistant. You approve every step.</p>
        <button onClick={signIn}>Sign in with GitHub</button>
      </main>
    );
  }

  const isOwner = user?.role === "owner";

  async function runScout() {
    await post("/scout/run");
    setMessage("Scout queued. New candidates appear in a minute or two.");
  }

  return (
    <div className="layout">
      <header>
        <h1>ContribPilot</h1>
        <span className="muted">{message}</span>
        <div className="row">
          {isOwner && <button onClick={runScout}>Run Scout</button>}
          <span className="muted">
            {user?.login} ({user?.role})
          </span>
          <button className="secondary" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>
      <aside>
        <Metrics />
        <ContributionList selected={selected} onSelect={setSelected} />
        <CandidateList isOwner={isOwner} onStarted={setSelected} />
      </aside>
      <section>
        {selected ? <ContributionDetail id={selected} isOwner={isOwner} /> : <p className="muted">Pick a contribution.</p>}
      </section>
    </div>
  );
}
