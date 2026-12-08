import ast
import re
from dataclasses import dataclass

MAX_CHUNK_LINES = 150
LARGE_CLASS_LINES = 80
STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "do",
    "does",
    "for",
    "from",
    "how",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "self",
    "the",
    "this",
    "to",
    "what",
    "when",
    "where",
    "which",
    "with",
}


@dataclass
class Chunk:
    path: str
    symbol: str
    start_line: int
    end_line: int
    content: str


def split_identifiers(text: str) -> str:
    """Expand code names into words: 'parseHttpConfig' and 'parse_http_config' both add 'parse http config'."""
    words = []
    for name in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
        words.append(name.lower())
        parts = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+", name)
        if len(parts) > 1:
            words.extend(part.lower() for part in parts)
    return " ".join(word for word in words if word not in STOP_WORDS)


def slice_lines(lines: list[str], start: int, end: int) -> str:
    """Return lines start..end (1-based, inclusive), capped at MAX_CHUNK_LINES."""
    end = min(end, start + MAX_CHUNK_LINES - 1)
    return "\n".join(lines[start - 1 : end])


def function_chunk(path: str, lines: list[str], node: ast.AST, symbol: str) -> Chunk:
    """Make one chunk for a function or method, including its decorators."""
    start = min([node.lineno] + [decorator.lineno for decorator in node.decorator_list])
    return Chunk(path, symbol, start, node.end_lineno, slice_lines(lines, start, node.end_lineno))


def class_chunks(path: str, lines: list[str], node: ast.ClassDef) -> list[Chunk]:
    """Keep small classes whole; split large classes into a header plus one chunk per method."""
    if node.end_lineno - node.lineno <= LARGE_CLASS_LINES:
        return [Chunk(path, node.name, node.lineno, node.end_lineno, slice_lines(lines, node.lineno, node.end_lineno))]
    methods = [child for child in node.body if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))]
    header_end = (methods[0].lineno - 1) if methods else node.end_lineno
    chunks = [Chunk(path, node.name, node.lineno, header_end, slice_lines(lines, node.lineno, header_end))]
    for method in methods:
        chunks.append(function_chunk(path, lines, method, f"{node.name}.{method.name}"))
    return chunks


def chunk_python_file(path: str, source: str) -> list[Chunk]:
    """Split a Python file at function and class boundaries using the built-in ast module."""
    lines = source.splitlines()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [Chunk(path, "<module>", 1, len(lines), slice_lines(lines, 1, len(lines)))] if lines else []
    chunks = []
    covered = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            chunks.append(function_chunk(path, lines, node, node.name))
        elif isinstance(node, ast.ClassDef):
            chunks.extend(class_chunks(path, lines, node))
        else:
            continue
        covered.update(range(node.lineno, node.end_lineno + 1))
    module_lines = [line for number, line in enumerate(lines, start=1) if number not in covered and line.strip()]
    if module_lines:
        chunks.insert(0, Chunk(path, "<module>", 1, len(lines), "\n".join(module_lines[:MAX_CHUNK_LINES])))
    return chunks
