export default function DiffView({ diff }: { diff: string }) {
  if (!diff) return <p className="muted">No code changes.</p>;
  return (
    <pre className="diff">
      {diff.split("\n").map((line, index) => {
        const kind = line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "remove" : "";
        return (
          <div key={index} className={kind}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}
