from app import search
from app.chunking import chunk_python_file, split_identifiers

FILES = {
    "pkg/http.py": '''import time

MAX_RETRIES = 3


def retry_request(send, attempts=MAX_RETRIES):
    """Call send() again when it fails."""
    for attempt in range(attempts):
        try:
            return send()
        except ConnectionError:
            time.sleep(2 ** attempt)
    raise ConnectionError("gave up")


class HttpClient:
    def get(self, url):
        return retry_request(lambda: url)
''',
    "pkg/config.py": '''def parse_config(text):
    """Read key=value lines into a dict."""
    result = {}
    for line in text.splitlines():
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result
''',
}


def test_split_identifiers_expands_snake_and_camel_case():
    words = split_identifiers("parseHttpConfig retry_request").split()
    assert {"parsehttpconfig", "parse", "http", "config", "retry_request", "retry", "request"} <= set(words)


def test_chunks_follow_functions_and_classes():
    chunks = chunk_python_file("pkg/http.py", FILES["pkg/http.py"])
    symbols = [chunk.symbol for chunk in chunks]
    assert symbols == ["<module>", "retry_request", "HttpClient"]
    retry = chunks[1]
    assert retry.start_line == 6 and "def retry_request" in retry.content


def test_syntax_error_file_becomes_one_chunk():
    chunks = chunk_python_file("bad.py", "def broken(:\n    pass\n")
    assert [chunk.symbol for chunk in chunks] == ["<module>"]


def test_keyword_search_finds_split_identifier():
    search.index_repo("demo/repo", FILES)
    results = search.hybrid_search("demo/repo", "parse config file", mode="keyword", use_rerank=False)
    assert results[0]["symbol"] == "parse_config"


def test_hybrid_search_combines_both_retrievers():
    search.index_repo("demo/repo", FILES)
    results = search.hybrid_search("demo/repo", "retry a failed request", use_rerank=False)
    assert results[0]["symbol"] == "retry_request"
    assert all("score" in item for item in results)


def test_reindex_replaces_old_chunks():
    search.index_repo("demo/repo", FILES)
    search.index_repo("demo/repo", {"one.py": "def compute_total():\n    return 1\n"})
    results = search.hybrid_search("demo/repo", "compute total", mode="keyword", use_rerank=False)
    assert [item["symbol"] for item in results] == ["compute_total"]


def test_reciprocal_rank_fusion_rewards_agreement():
    a, b, c = {"id": 1}, {"id": 2}, {"id": 3}
    fused = search.reciprocal_rank_fusion([[a, b], [b, c]], k=60)
    assert [item["id"] for item in fused] == [2, 1, 3]


def test_find_symbol_is_fuzzy():
    search.index_repo("demo/repo", FILES)
    results = search.find_symbol("demo/repo", "parse_configs")
    assert results[0]["symbol"] == "parse_config"
