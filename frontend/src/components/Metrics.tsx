import { usePolling } from "../usePolling";

type MetricsData = {
  contributions: { status: string; n: number }[];
  llm_by_agent: { agent: string; calls: number; cost_usd: number; avg_latency_ms: number }[];
};

export default function Metrics() {
  const { data } = usePolling<MetricsData>("/metrics", 30000);
  if (!data) return null;
  const merged = data.contributions.find((row) => row.status === "merged")?.n ?? 0;
  const total = data.contributions.reduce((sum, row) => sum + row.n, 0);
  const cost = data.llm_by_agent.reduce((sum, row) => sum + Number(row.cost_usd), 0);
  const calls = data.llm_by_agent.reduce((sum, row) => sum + row.calls, 0);

  return (
    <div className="card metrics">
      <div><strong>{merged}</strong><span>merged</span></div>
      <div><strong>{total}</strong><span>contributions</span></div>
      <div><strong>{calls}</strong><span>LLM calls</span></div>
      <div><strong>${cost.toFixed(3)}</strong><span>paid-tier equivalent</span></div>
    </div>
  );
}
