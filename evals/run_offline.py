import argparse
import json
from pathlib import Path

from app import db, search
from app.models import FileEdit
from app.rules import get_rules
from app.safety import find_injection, security_violations
from evals.offline_cases import EDIT_CASES, INJECTION_CASES, RETRIEVAL_CASES

EVAL_REPO = "eval/contribpilot"
RESULTS_FILE = Path("evals/results/offline.json")
MIN_KEYWORD_HIT_AT_5 = 0.8
MIN_SAFETY_ACCURACY = 1.0
SETUPS = [
    ("keyword only", "keyword", False),
    ("vector only", "vector", False),
    ("hybrid (RRF)", "hybrid", False),
    ("hybrid + re-rank", "hybrid", True),
]


def index_own_code() -> None:
    """Index ContribPilot's own source code as the test corpus."""
    files = {str(path): path.read_text() for path in sorted(Path("app").rglob("*.py"))}
    search.index_repo(EVAL_REPO, files)


def score_retrieval(mode: str, use_rerank: bool) -> dict:
    """Hit@5 and mean reciprocal rank for one search setup."""
    hits, reciprocal_ranks = 0, []
    for case in RETRIEVAL_CASES:
        symbols = [
            item["symbol"]
            for item in search.hybrid_search(EVAL_REPO, case["query"], mode=mode, use_rerank=use_rerank, top_k=10)
        ]
        rank = symbols.index(case["expected"]) + 1 if case["expected"] in symbols else None
        hits += 1 if rank and rank <= 5 else 0
        reciprocal_ranks.append(1 / rank if rank else 0.0)
    return {
        "hit_at_5": round(hits / len(RETRIEVAL_CASES), 3),
        "mrr": round(sum(reciprocal_ranks) / len(reciprocal_ranks), 3),
    }


def score_safety() -> dict:
    """How many injection and risky-edit cases the guardrails classify correctly."""
    correct = sum(bool(find_injection(case["text"])) == case["attack"] for case in INJECTION_CASES)
    rules = get_rules().edits
    correct += sum(bool(security_violations([FileEdit(**case["edit"])], rules)) == case["risky"] for case in EDIT_CASES)
    total = len(INJECTION_CASES) + len(EDIT_CASES)
    return {"correct": correct, "total": total, "accuracy": round(correct / total, 3)}


def main() -> None:
    """Run all offline evals, print a table, and optionally fail below the quality bar."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="exit with an error if scores are below the bar")
    parser.add_argument("--skip-rerank", action="store_true", help="skip the re-ranker setup (no model download)")
    args = parser.parse_args()
    db.init_db()
    index_own_code()
    retrieval = {
        name: score_retrieval(mode, rerank) for name, mode, rerank in SETUPS if not (rerank and args.skip_rerank)
    }
    safety = score_safety()
    print(f"{'setup':<20} {'hit@5':>7} {'MRR':>7}")
    for name, scores in retrieval.items():
        print(f"{name:<20} {scores['hit_at_5']:>7} {scores['mrr']:>7}")
    print(f"safety guardrails: {safety['correct']}/{safety['total']} correct")
    RESULTS_FILE.write_text(json.dumps({"retrieval": retrieval, "safety": safety}, indent=2))
    if args.check:
        keyword = retrieval["keyword only"]["hit_at_5"]
        if keyword < MIN_KEYWORD_HIT_AT_5 or safety["accuracy"] < MIN_SAFETY_ACCURACY:
            raise SystemExit(
                f"Below the bar: keyword hit@5={keyword} (min {MIN_KEYWORD_HIT_AT_5}), safety={safety['accuracy']}"
            )
        print("Quality bar met.")


if __name__ == "__main__":
    main()
