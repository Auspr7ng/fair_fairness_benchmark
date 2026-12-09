"""Exercise every tool named in the Team 2 Agent Tools Report.

PDF-processing tools run on all five test papers. Record-only components and
the repository-script lister use bounded synthetic checks, as they do not read
paper PDFs. Live ask_llm/find_eval_metrics agent checks are in verify_agents.py.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))

from team.agent.basic_agent import list_reproduction_scripts  # noqa: E402
from team.agent.initialization_tool import create_initialization_tool  # noqa: E402
from team.eval_metrics_tool.metric_extractor import extract_eval_metrics  # noqa: E402
from team.eval_metrics_tool.metric_matcher import find_metrics  # noqa: E402
from team.eval_metrics_tool.metric_ranker import rank_metrics  # noqa: E402
from team.eval_metrics_tool.metric_selector import select_metrics  # noqa: E402
from team.eval_metrics_tool.pdf_reader import read_pdf  # noqa: E402
from team.eval_metrics_tool.section_selector import llm_text  # noqa: E402
from team.eval_metrics_tool.section_splitter import build_paper  # noqa: E402
from team.initialize_metrics_record_tool import initialize_metrics_record  # noqa: E402
from team.insert_into_record_tool.langchain_tool import create_record_tools  # noqa: E402
from team.insert_into_record_tool.record_storage import read_json, write_json  # noqa: E402
from team.insert_into_record_tool.record_updater import MetricsRecord, update_record_file  # noqa: E402
from team.insert_into_record_tool.record_validator import validate_metric, validate_record, validate_value  # noqa: E402
from team.paper_pipeline import run_pipeline  # noqa: E402
from verify_pdf_tools import prepare_papers  # noqa: E402


def rejects(fn, error: type[Exception]) -> bool:
    try:
        fn()
    except error:
        return True
    return False


def check_record_components() -> dict:
    validate_metric("Accuracy")
    validate_value(0.9)
    valid = validate_record({"Accuracy": None, "AUC": 0.7})
    checks = {
        "record_validator": {
            "valid_record_copied": valid == {"Accuracy": None, "AUC": 0.7},
            "empty_metric_rejected": rejects(lambda: validate_metric(""), ValueError),
            "boolean_rejected": rejects(lambda: validate_value(True), TypeError),
            "numeric_string_rejected": rejects(lambda: validate_value("0.9"), TypeError),
            "nonfinite_rejected": rejects(lambda: validate_value(math.nan), ValueError),
        }
    }
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "record.json"
        write_json(valid, path)
        first = read_json(path)
        refused = rejects(lambda: write_json({"Accuracy": 0.1}, path), FileExistsError)
        write_json({"Accuracy": None, "AUC": 0.7}, path, overwrite=True)
        no_temp = sorted(x.name for x in path.parent.iterdir()) == ["record.json"]
        checks["record_storage"] = {
            "round_trip": first == valid,
            "overwrite_protected": refused,
            "atomic_temp_cleanup": no_temp,
        }
        record = MetricsRecord.load_json(path)
        record.insert_into_record("Accuracy", 0.9)
        other_preserved = record.record["AUC"] == 0.7
        record.save_json(path, overwrite=True)
        updated = update_record_file(path, "Accuracy", 0.8)
        unknown_rejected = rejects(lambda: update_record_file(path, "Unknown", 0.5), KeyError)
        checks["record_updater"] = {
            "existing_entry_updated": updated.record["Accuracy"] == 0.8,
            "other_entry_preserved": other_preserved and updated.record["AUC"] == 0.7,
            "unknown_metric_rejected": unknown_rejected,
        }
        show, update = create_record_tools(path)
        before = json.loads(show.invoke({}))
        changed = json.loads(update.invoke({"metric": "Accuracy", "value": 0.6}))
        invalid = json.loads(update.invoke({"metric": "Unknown", "value": 0.5}))
        after = json.loads(show.invoke({}))
        checks["show_current_record"] = {"read_back": before["metrics"] == updated.record}
        checks["update_metric"] = {
            "saved_supplied_value": changed.get("updated", {}).get("value") == 0.6
            and after["metrics"]["Accuracy"] == 0.6,
            "unknown_metric_error": bool(invalid.get("error")),
        }
    scripts = list_reproduction_scripts.invoke({}).splitlines()
    checks["list_reproduction_scripts"] = {
        "script_count": len(scripts), "all_python_files": all(x.endswith(".py") for x in scripts)
    }
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--papers-dir", type=Path, default=HERE / "papers")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sources = prepare_papers(args.papers_dir, args.download)
    result = {
        "repo_commit": subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip(),
        "papers": [], "shared": check_record_components(),
        "live_model_evidence": "agent_comparison_results.json",
    }
    for source in sources:
        pdf_path = args.papers_dir / source["file"]
        pages = read_pdf(str(pdf_path))
        paper = build_paper(pages)
        selected_text = llm_text(paper)
        matches = find_metrics(selected_text)
        ranked = rank_metrics(paper)
        selection = select_metrics(paper, top_k=5, use_llm=False)
        extracted = extract_eval_metrics(str(pdf_path), top_k=5, use_llm=False)
        initialized = initialize_metrics_record(str(pdf_path), selection.names)
        with tempfile.TemporaryDirectory() as directory:
            pipeline_path = Path(directory) / "pipeline.json"
            pipeline = run_pipeline(str(pdf_path), pipeline_path, metrics=selection.names,
                                    use_llm=False)
            tool_path = Path(directory) / "agent_record.json"
            initialize_tool = create_initialization_tool(tool_path)
            tool_result = json.loads(initialize_tool.invoke({"pdf_path": str(pdf_path),
                                                             "metrics": selection.names}))
            show, _update = create_record_tools(tool_path)
            shown = json.loads(show.invoke({}))
            checks = {
                "reader_has_text": len(pages) > 0 and any(p.text.strip() for p in pages),
                "splitter_has_sections": bool(paper.sections),
                "selector_has_text": bool(selected_text),
                "extractor_matches_selector": extracted == selection.names,
                "pipeline_matches_initializer": pipeline["metrics"] == initialized
                and read_json(pipeline_path) == initialized,
                "agent_initializer_matches_core": tool_result.get("metrics") == initialized,
                "show_current_record_matches": shown.get("metrics") == initialized,
            }
        item = {
            "pdf": source["file"],
            "pdf_reader": {"pages": len(pages), "text_chars": sum(len(p.text) for p in pages),
                           "extracted_tables": sum(len(p.tables) for p in pages)},
            "section_splitter": {"section_count": len(paper.sections),
                                 "kinds": dict(Counter(s.kind for s in paper.sections)),
                                 "tagged_tables": len(paper.tables)},
            "section_selector": {"llm_text_chars": len(selected_text)},
            "metric_matcher": {"mentions": len(matches),
                               "unique_names": sorted({m.metric for m in matches})},
            "metric_ranker": {"top_five": [{"name": m.name, "score": m.score,
                                           "reported": m.reported} for m in ranked[:5]]},
            "metric_selector": {"source": selection.source, "names": selection.names},
            "metric_extractor": {"names": extracted},
            "initialize_metrics_record": initialized,
            "paper_pipeline": {"source": pipeline["source"], "unresolved": pipeline["unresolved"]},
            "checks": checks,
        }
        result["papers"].append(item)
        print(json.dumps({"pdf": source["file"], "checks": checks}, ensure_ascii=False), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    all_checks = [value for item in result["papers"] for value in item["checks"].values()]
    all_checks += [value for group in result["shared"].values()
                   for value in group.values() if isinstance(value, bool)]
    return 0 if all(all_checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
