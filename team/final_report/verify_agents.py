"""Rerun the five-PDF agent check using Purdue GenAI Studio.

Set GENAI_API_KEY in the environment. The key is never written to output.
Model answers can vary; compare the new output with agent_comparison_results.json
as a dated observation, not as a deterministic test fixture.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import signal
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))

from langchain_openai import ChatOpenAI  # noqa: E402
from team.agent.basic_agent import build_agent  # noqa: E402
from team.agent.initialization_tool import create_initialization_tool  # noqa: E402
from team.insert_into_record_tool.langchain_tool import create_record_tools  # noqa: E402
from verify_pdf_tools import prepare_papers  # noqa: E402

selector_module = importlib.import_module("team.eval_metrics_tool.metric_selector.selection")
real_ask_llm = selector_module.ask_llm

BASE = "https://genai.rcac.purdue.edu/api"
MODELS = ("gpt-oss:120b", "qwen3.8:27b")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--papers-dir", type=Path, default=HERE / "papers")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--key-file", type=Path, help="Optional private file containing the Purdue key")
    parser.add_argument("--models", nargs="+", default=list(MODELS))
    parser.add_argument("--paper", help="Optional one PDF filename from paper_sources.json")
    parser.add_argument("--timeout-seconds", type=int, default=90)
    args = parser.parse_args()
    key = (args.key_file.read_text().strip() if args.key_file else
           os.getenv("GENAI_API_KEY") or os.getenv("OPENAI_API_KEY"))
    if not key:
        parser.error("Set GENAI_API_KEY or OPENAI_API_KEY before running")
    sources = prepare_papers(args.papers_dir)
    if args.paper:
        sources = [source for source in sources if source["file"] == args.paper]
        if not sources:
            parser.error(f"Unknown PDF filename: {args.paper}")
    os.environ["OPENAI_API_KEY"] = key
    os.environ["EVAL_METRICS_API_BASE"] = BASE
    args.output.parent.mkdir(parents=True, exist_ok=True)
    record_dir = args.output.parent / "records"
    record_dir.mkdir(exist_ok=True)
    result = {"models": args.models, "papers": []}

    def timed_out(_signum, _frame):
        raise TimeoutError("Agent call exceeded the per-model deadline")

    previous_handler = signal.signal(signal.SIGALRM, timed_out)
    for source in sources:
        paper = {"pdf": source["file"], "agents": []}
        for model_name in args.models:
            os.environ["EVAL_METRICS_MODEL"] = f"openai/{model_name}"
            model = ChatOpenAI(model=model_name, base_url=BASE, api_key=key,
                               temperature=0, timeout=120)
            agent = build_agent(model=model)
            pdf_path = args.papers_dir / source["file"]
            raw_names = []

            def capture(*call_args, **call_kwargs):
                nonlocal raw_names
                raw_names = real_ask_llm(*call_args, **call_kwargs)
                return raw_names

            selector_module.ask_llm = capture
            signal.alarm(args.timeout_seconds)
            try:
                response = agent.invoke({"messages": [{"role": "user", "content":
                    f"Call find_eval_metrics on {pdf_path}. Report its exact returned result and source."}]})
            except Exception as exc:
                run = {"model": model_name, "tool_called": False,
                       "raw_model_names": raw_names, "error": type(exc).__name__}
                paper["agents"].append(run)
                print(json.dumps({"pdf": source["file"], **run}, ensure_ascii=False), flush=True)
                result["papers"] = [*result["papers"], paper]
                args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
                result["papers"].pop()
                continue
            finally:
                signal.alarm(0)
                selector_module.ask_llm = real_ask_llm
            tool_messages = [m for m in response["messages"]
                             if getattr(m, "type", None) == "tool"
                             and getattr(m, "name", None) == "find_eval_metrics"]
            if not tool_messages:
                raise RuntimeError(f"Agent did not call find_eval_metrics for {source['file']}")
            tool_output = json.loads(tool_messages[-1].content)
            record_path = record_dir / f"{pdf_path.stem}_{model_name.replace(':', '_').replace('.', '_')}.json"
            initialize = create_initialization_tool(record_path)
            initialized = json.loads(initialize.invoke({"pdf_path": str(pdf_path),
                                                          "metrics": tool_output["metrics"]}))
            show, _update = create_record_tools(record_path)
            shown = json.loads(show.invoke({}))
            run = {"model": model_name, "tool_called": True, "raw_model_names": raw_names,
                   "tool_output": tool_output,
                   "initialized": initialized["metrics"],
                   "show_matches": initialized["metrics"] == shown["metrics"]}
            paper["agents"].append(run)
            print(json.dumps({"pdf": source["file"], **run}, ensure_ascii=False), flush=True)
            result["papers"] = [*result["papers"], paper]
            args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
            result["papers"].pop()
        result["papers"].append(paper)
    signal.signal(signal.SIGALRM, previous_handler)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
