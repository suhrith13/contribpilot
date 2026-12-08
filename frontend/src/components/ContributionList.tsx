import { usePolling } from "../usePolling";

type Contribution = { id: number; repo: string; issue_number: number; title: string; status: string; waiting_for: string | null };

export default function ContributionList({ selected, onSelect }: { selected: number | null; onSelect: (id: number) => void }) {
  const { data } = usePolling<Contribution[]>("/contributions");

  return (
    <div className="card">
      <h2>Contributions</h2>
      {data?.length === 0 && <p className="muted">Nothing started yet.</p>}
      {data?.map((item) => (
        <button key={item.id} className={`item select ${item.id === selected ? "active" : ""}`} onClick={() => onSelect(item.id)}>
          <strong>
            {item.repo}#{item.issue_number}
          </strong>
          <span className={`badge ${item.waiting_for ?? item.status}`}>{item.waiting_for ?? item.status}</span>
        </button>
      ))}
    </div>
  );
}
