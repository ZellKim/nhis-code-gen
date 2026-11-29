"""Search the bundled NHIS reference catalog without accessing research data."""

import argparse
import csv
import json
import re
import sys
from pathlib import Path


CATALOG_DATE = "20261111"
ASSETS = Path(__file__).resolve().parents[1] / "assets"
COMMON_FIELDS = ("source_id", "table", "variable", "kind", "source_file", "sheet", "variable_cell")
VARIABLE_FIELDS = (
    "description", "years", "year_basis", "year_cells", "data_type", "type_cells",
    "length", "length_cells", "description_cells", "value_codes", "value_cells", "notes",
)
VALUE_FIELDS = ("code", "meaning", "context", "code_cell", "meaning_cells", "source_cells", "notes")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="변수명 또는 한글 설명. --values에서는 정확한 변수명")
    parser.add_argument("--source", choices=("codebook", "application", "layout", "screening", "institution"))
    parser.add_argument("--table", help="원본이 명시한 표. 표 미기재 후보는 별도 표시")
    parser.add_argument("--year", type=int, help="자료연도. 연도 미기재 후보는 별도 표시")
    parser.add_argument("--values", action="store_true", help="변수의 값코드와 조건 조회")
    parser.add_argument("--code", help="--values와 함께 쓸 정확한 값코드. 앞자리 0 보존")
    parser.add_argument("--limit", type=int, default=10, help="표시할 최대 행 수 (기본 10)")
    args = parser.parse_args()
    if not args.query.strip() or (args.table is not None and not args.table.strip()):
        parser.error("검색어나 표명은 비울 수 없습니다.")
    if args.limit < 1:
        parser.error("--limit에는 1 이상의 정수를 지정하세요.")
    if args.year is not None and not 1000 <= args.year <= 9999:
        parser.error("--year에는 네 자리 연도를 지정하세요.")
    if args.code is not None and not args.values:
        parser.error("--code는 --values와 함께 사용하세요.")
    return args


def year_matches(documented, wanted):
    if not documented:
        return "unknown"
    match = re.fullmatch(r"(\d{4})(?:\s*[–~-]\s*(\d{4}))?", documented)
    if not match:
        return "unknown"
    first, last = match.groups()
    return "match" if int(first) <= wanted <= int(last or first) else "mismatch"


def search(args):
    query = args.query.strip().casefold()
    table = args.table.strip().casefold() if args.table else None
    name = "value_codes" if args.values else "variables"
    fields = COMMON_FIELDS + (VALUE_FIELDS if args.values else VARIABLE_FIELDS)
    matches = []
    path = ASSETS / f"nhis_{name}_{CATALOG_DATE}.csv"
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            if args.source and args.source != row["source_id"]:
                continue
            variable = row["variable"].casefold()
            exact = query == variable
            if args.values:
                if not exact or (args.code is not None and args.code != row["code"]):
                    continue
            elif not exact and query not in variable and query not in row["description"].casefold():
                continue
            documented_table = row["table"].casefold()
            if table and documented_table and table != documented_table:
                continue
            result = {key: row[key] for key in fields}
            uncertain = 0
            if table:
                result["table_match"] = "match" if documented_table else "unknown"
                uncertain += not documented_table
            if args.year is not None:
                status = year_matches(row.get("years", ""), args.year)
                if status == "mismatch":
                    continue
                result["year_match"] = status
                uncertain += status == "unknown"
            matches.append(((not exact, uncertain), result))

    matches.sort(key=lambda match: match[0])
    return {
        "catalog_date": CATALOG_DATE,
        "scope": "원문 명세의 참고값. 실제 연구의 제공 여부와 SAS 저장형·길이는 미확인.",
        "total": len(matches),
        "returned": min(len(matches), args.limit),
        "results": [record for _, record in matches[:args.limit]],
    }


if __name__ == "__main__":
    args = parse_args()
    try:
        output = search(args)
    except OSError as error:
        sys.exit(f"카탈로그를 읽지 못했습니다: {error}")
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(output, ensure_ascii=False, indent=2))
