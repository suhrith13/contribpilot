import re

from app import db
from app.chunking import Chunk, chunk_python_file, split_identifiers
from app.embeddings import embed, rerank
from app.rules import get_rules
from app.settings import get_settings

BATCH_SIZE = 64


def chunk_text(chunk: Chunk) -> str:
    """The text we embed: file path and symbol name give the model useful context."""
    return f"{chunk.path} {chunk.symbol}\n{chunk.content}"


def index_repo(repo: str, files: dict[str, str]) -> int:
    """Replace the stored index for a repo with fresh chunks from these files."""
    chunks = [chunk for path, source in files.items() for chunk in chunk_python_file(path, source)]
    with db.connect() as conn:
        conn.execute("DELETE FROM code_chunks WHERE repo = %s", (repo,))
        for start in range(0, len(chunks), BATCH_SIZE):
            batch = chunks[start : start + BATCH_SIZE]
            vectors = embed([chunk_text(chunk) for chunk in batch])
            for chunk, vector in zip(batch, vectors, strict=False):
                conn.execute(
                    """INSERT INTO code_chunks
                       (repo, path, symbol, start_line, end_line, content, search_text, embedding)
                       VALUES (%s, %s, %s, %s, %s, %s, to_tsvector('english', %s), %s::vector)""",
                    (
                        repo,
                        chunk.path,
                        chunk.symbol,
                        chunk.start_line,
                        chunk.end_line,
                        chunk.content,
                        split_identifiers(f"{chunk.path} {chunk.symbol} {chunk.content}"),
                        vector,
                    ),
                )
    return len(chunks)


def keyword_query(text: str) -> str:
    """Turn free text into an OR query for Postgres full-text search."""
    words = sorted(set(re.findall(r"[a-z0-9]+", split_identifiers(text))))
    return " | ".join(words)


def keyword_search(repo: str, query: str, limit: int) -> list[dict]:
    """Find chunks that share exact words or code names with the query."""
    tsquery = keyword_query(query)
    if not tsquery:
        return []
    return db.fetch_all(
        """SELECT id, path, symbol, start_line, end_line, content
           FROM code_chunks, to_tsquery('english', %s) AS q
           WHERE repo = %s AND search_text @@ q
           ORDER BY ts_rank_cd(search_text, q) DESC, id
           LIMIT %s""",
        (tsquery, repo, limit),
    )


def vector_search(repo: str, query: str, limit: int) -> list[dict]:
    """Find chunks whose meaning is closest to the query."""
    vector = embed([query])[0]
    return db.fetch_all(
        """SELECT id, path, symbol, start_line, end_line, content
           FROM code_chunks WHERE repo = %s
           ORDER BY embedding <=> %s::vector, id
           LIMIT %s""",
        (repo, vector, limit),
    )


def reciprocal_rank_fusion(result_lists: list[list[dict]], k: int) -> list[dict]:
    """Merge ranked lists: each item scores 1/(k + rank) in every list it appears in."""
    scores, items = {}, {}
    for results in result_lists:
        for rank, item in enumerate(results, start=1):
            scores[item["id"]] = scores.get(item["id"], 0.0) + 1.0 / (k + rank)
            items[item["id"]] = item
    ordered = sorted(scores, key=scores.get, reverse=True)
    return [{**items[item_id], "score": scores[item_id]} for item_id in ordered]


def apply_rerank(query: str, results: list[dict]) -> list[dict]:
    """Re-order results with a cross-encoder that reads query and code together."""
    if not results:
        return results
    scores = rerank(query, [f"{item['path']} {item['symbol']}\n{item['content'][:2000]}" for item in results])
    paired = sorted(zip(scores, results, strict=False), key=lambda pair: pair[0], reverse=True)
    return [{**item, "score": score} for score, item in paired]


def hybrid_search(
    repo: str, query: str, mode: str = "hybrid", use_rerank: bool | None = None, top_k: int | None = None
) -> list[dict]:
    """Search code with keyword, vector, or both (fused), optionally re-ranked."""
    rules = get_rules().search
    top_k = top_k or rules.top_k
    pool = rules.candidates_per_retriever
    if use_rerank is None:
        use_rerank = get_settings().rerank_enabled
    if mode == "keyword":
        results = keyword_search(repo, query, pool)
    elif mode == "vector":
        results = vector_search(repo, query, pool)
    else:
        results = reciprocal_rank_fusion(
            [keyword_search(repo, query, pool), vector_search(repo, query, pool)], rules.rrf_k
        )
    if use_rerank:
        results = apply_rerank(query, results[:pool])
    return results[:top_k]


def find_symbol(repo: str, name: str, limit: int = 5) -> list[dict]:
    """Fuzzy-match a function or class name, so 'parse_config' also finds 'parse_configs'."""
    return db.fetch_all(
        """SELECT id, path, symbol, start_line, end_line, content, similarity(symbol, %s) AS score
           FROM code_chunks WHERE repo = %s AND symbol %% %s
           ORDER BY score DESC LIMIT %s""",
        (name, repo, name, limit),
    )
