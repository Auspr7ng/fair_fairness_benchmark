"""Update one metric in an explicitly selected JSON record."""

import argparse
import json
from pathlib import Path

from . import update_record_file


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, help="JSON record to update")
    parser.add_argument("metric", help="Existing metric name, for example F1")
    parser.add_argument("value", type=float, help="New numeric metric value")
    evidence = parser.add_argument_group("evidence", "where the paper reports the value")
    evidence.add_argument("--page", type=int)
    for name in ("table", "row", "column", "dataset", "condition", "quote", "note"):
        evidence.add_argument(f"--{name}")
    args = parser.parse_args()

    supplied = {name: getattr(args, name) for name in
                ("page", "table", "row", "column", "dataset", "condition", "quote", "note")}
    supplied = {k: v for k, v in supplied.items() if v is not None} or None
    if supplied:
        supplied["method"] = "manual update"
    record = update_record_file(args.record, args.metric, args.value, supplied)
    print(json.dumps(record.to_json_data(), indent=2))


if __name__ == "__main__":
    main()
