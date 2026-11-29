"""Find a SAS macro or table in selected source files, using a current code-review-graph index when available."""

import argparse
from bisect import bisect_right
import hashlib
import re
import sqlite3
from contextlib import closing, nullcontext
from pathlib import Path


def open_graph(root):
    db = root / ".code-review-graph" / "graph.db"
    if not db.is_file():
        return None
    # An immutable connection ignores uncommitted sidecars. Use the current sources if one is active.
    for suffix in ("-wal", "-journal"):
        sidecar = db.with_name(db.name + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            return None
    return sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)


def graph_refs(conn, path, relative, raw, symbol):
    keys = (path.as_posix(), str(path), relative.as_posix(), str(relative))
    rows = conn.execute(
        "SELECT file_path, file_hash FROM nodes WHERE kind='File' AND file_path IN (?,?,?,?)", keys
    ).fetchall()
    if not rows:
        return "unindexed", []
    digest = hashlib.sha256(raw).hexdigest()
    current = next((key for key, saved in rows if saved == digest), None)
    if current is None:
        return "stale", []

    hits = [(line, f"definition {name}") for name, line in conn.execute(
        "SELECT name, line_start FROM nodes WHERE file_path=? AND name=? COLLATE NOCASE AND kind!='File'",
        (current, symbol),
    )]
    edge_types = "kind='CALLS'" if symbol.startswith("%") else "kind IN ('IMPORTS_FROM','REFERENCES')"
    wanted = symbol.lstrip("%").casefold()
    for kind, source, target, line in conn.execute(
        "SELECT kind, source_qualified, target_qualified, line FROM edges WHERE file_path=? AND " + edge_types,
        (current,),
    ):
        left = source.rsplit("::", 1)[-1] if "::" in source else Path(source).name
        right = target.rsplit("::", 1)[-1] if "::" in target else target
        if wanted in (left.lstrip("%").casefold(), right.lstrip("%").casefold()):
            hits.append((line, f"{kind} {left} -> {right}"))
    return "current", sorted(set((line, label) for line, label in hits if line and line > 0))


def source_text(raw):
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp949")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Study root containing the optional .code-review-graph directory")
    parser.add_argument("symbol", help="Macro such as %first_dx, or a table such as out.first_dx")
    parser.add_argument("files", nargs="+", type=Path, help="Active SAS source paths, relative to the project or absolute")
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    if args.symbol.startswith("%"):
        name = re.escape(args.symbol[1:])
        pattern = rf"%(?:macro\s+)?{name}(?!\w)"
    else:
        pattern = r"(?<!\w)" + r"\s*\.\s*".join(re.escape(p) for p in args.symbol.split(".")) + r"(?!\w)"
    literal = re.compile(pattern, re.IGNORECASE)
    try:
        conn = open_graph(root)
    except (OSError, sqlite3.Error) as exc:
        print(f"graph unavailable: {exc}")
        conn = None

    with closing(conn) if conn is not None else nullcontext():
        for file in args.files:
            path = (root / file).resolve()
            if not path.is_relative_to(root) or path.suffix.lower() not in (".sas", ".txt"):
                parser.error(f"expected a SAS source inside the project: {file}")
            rel = path.relative_to(root)
            try:
                raw = path.read_bytes()
                lines = source_text(raw).splitlines()
            except (OSError, UnicodeError) as exc:
                parser.error(str(exc))
            status, hits = "unavailable", []
            if conn is not None:
                try:
                    status, hits = graph_refs(conn, path, rel, raw, args.symbol)
                except sqlite3.Error as exc:
                    print(f"graph unavailable: {exc}")
            print(f"[{status}] {rel.as_posix()}")
            for num, label in hits:
                print(f"{rel.as_posix()}:{num}  {label}")
            seen = {num for num, _ in hits}
            body = "\n".join(lines)
            starts = [newline.end() for newline in re.finditer("\n", body)]
            for match in literal.finditer(body):
                num = 1 + bisect_right(starts, match.start())
                if num not in seen:
                    print(f"{rel.as_posix()}:{num}  source  {lines[num - 1].strip()}")
                    seen.add(num)


if __name__ == "__main__":
    main()
