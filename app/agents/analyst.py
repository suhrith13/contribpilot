import re

from app.mcp_client import call_tool

CODE_NAME = re.compile(r"`([A-Za-z_][A-Za-z0-9_.]*)`")
CONTRIBUTING_PATHS = ["CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md"]
MAX_CONTEXT_CHUNKS = 10


def add_unique(context: list[dict], chunks: list[dict]) -> None:
    """Append chunks we have not seen yet (same file and symbol)."""
    seen = {(chunk["path"], chunk["symbol"]) for chunk in context}
    for chunk in chunks:
        if (chunk["path"], chunk["symbol"]) not in seen:
            context.append(chunk)
            seen.add((chunk["path"], chunk["symbol"]))


def read_contributing(repo: str) -> str:
    """Return the first contributing guide found, trimmed."""
    for path in CONTRIBUTING_PATHS:
        text = call_tool("read_file", repo=repo, path=path)["text"]
        if text:
            return text[:4000]
    return ""


def analyze_issue(repo: str, title: str, body: str) -> dict:
    """Index the repo, then collect the code most relevant to the issue."""
    index = call_tool("index_repository", repo=repo)
    context: list[dict] = []
    for query in (title, f"{title}\n{body[:800]}"):
        add_unique(context, call_tool("search_code", repo=repo, query=query, top_k=6))
    for name in CODE_NAME.findall(body)[:5]:
        add_unique(context, call_tool("find_symbol", repo=repo, name=name.split(".")[-1])[:2])
    return {
        "context": context[:MAX_CONTEXT_CHUNKS],
        "contributing": read_contributing(repo),
        "indexed_chunks": index["chunks"],
    }
