import argparse
import ast
import json
import re
from pathlib import Path
from typing import Dict, List, Set, Tuple


def task_sort_key(tid: str) -> Tuple[int, str]:
    m = re.search(r"/(\d+)$", tid.strip())
    return (int(m.group(1)), tid) if m else (999_999, tid)


def _docstring_line_ranges(tree: ast.AST) -> List[Tuple[int, int]]:
    """Return 1-indexed (start_line, end_line) ranges for all docstrings in an AST."""
    ranges: List[Tuple[int, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                doc_node = body[0]
                if doc_node.lineno is not None and doc_node.end_lineno is not None:
                    ranges.append((doc_node.lineno, doc_node.end_lineno))
    return ranges


def strip_docstring_ast(code: str) -> str:
    """Remove docstrings cleanly via AST line ranges while preserving code & # comments."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code

    skip_lines: Set[int] = set()
    for start, end in _docstring_line_ranges(tree):
        for ln in range(start, end + 1):
            skip_lines.add(ln)

    if not skip_lines:
        return code.strip()

    lines = code.splitlines()
    kept = [line for idx, line in enumerate(lines, start=1) if idx not in skip_lines]
    return "\n".join(kept).strip()


def clean_code(
    raw_code: str,
    strip_docs: bool = True,
    remove_prints: bool = True,
) -> str:
    text = raw_code.strip()
    closed = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if closed:
        text = closed.group(1).strip()
    else:
        unclosed = re.search(r"```(?:python)?\s*\n(.*)$", text, re.DOTALL | re.IGNORECASE)
        if unclosed:
            text = unclosed.group(1).strip()

    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if re.match(r"^\s*(?:def|async def|import|from\s+\S+\s+import)\b", line):
            text = "\n".join(lines[idx:]).strip()
            break

    # Remove trailing '# Test cases' marker lines if present
    text = re.sub(r"\n\s*#\s*Test cases\s*$", "", text, flags=re.IGNORECASE).strip()

    if remove_prints:
        text = "\n".join(
            ln for ln in text.splitlines() if not re.match(r"^\s*print\s*\(", ln)
        ).strip()

    if strip_docs:
        text = strip_docstring_ast(text)

    return text


def is_syntax_failure(code: str, status: str) -> bool:
    low_status = status.lower()
    if any(k in low_status for k in ("syntaxerror", "indentationerror", "taberror")):
        return True
    try:
        ast.parse(code)
        return False
    except SyntaxError:
        return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Filter out syntax errors, sort by ID, and clean 50 buggy samples."
    )
    parser.add_argument("--in-jsonl", default="data/evalplus_failing_50.jsonl")
    parser.add_argument("--out-jsonl", default="data/evalplus_failing_50_final.jsonl")
    parser.add_argument("--target-count", type=int, default=50)
    parser.add_argument(
        "--no-strip-docs",
        action="store_true",
        help="Keep docstrings in the finalized buggy samples.",
    )
    parser.add_argument("--keep-prints", action="store_true")
    args = parser.parse_args()

    should_strip_docs = not args.no_strip_docs

    by_tid: Dict[str, dict] = {}
    skipped_syntax = 0

    with open(args.in_jsonl, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            obj = json.loads(line)
            tid = obj.get("task_id", "")
            status = str(obj.get("status", ""))
            raw_sol = obj.get("solution") or obj.get("completion") or ""
            cleaned = clean_code(
                raw_sol,
                strip_docs=should_strip_docs,
                remove_prints=not args.keep_prints,
            )

            if is_syntax_failure(cleaned, status):
                skipped_syntax += 1
                continue

            if tid and tid not in by_tid:
                by_tid[tid] = {
                    **obj,
                    "solution": cleaned,
                    "ast_parses": True,
                }

    ordered_tids = sorted(by_tid.keys(), key=task_sort_key)
    selected = [by_tid[tid] for tid in ordered_tids[: args.target_count]]

    out_path = Path(args.out_jsonl)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as out_f:
        for row in selected:
            out_f.write(json.dumps(row) + "\n")

    print(
        f"Skipped syntax/unparseable: {skipped_syntax} | "
        f"Saved {len(selected)} ordered samples (strip_docs={should_strip_docs}) -> {out_path}"
    )


if __name__ == "__main__":
    main()