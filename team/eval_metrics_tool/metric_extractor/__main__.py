import argparse
import sys

from team.eval_metrics_tool.metric_selector import select_metrics
from team.eval_metrics_tool.pdf_reader import PDFReadError
from team.eval_metrics_tool.section_selector import model_input

from . import extract_paper


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m team.eval_metrics_tool.metric_extractor",
                                description="List the main evaluation metrics a paper reports.")
    p.add_argument("pdf")
    p.add_argument("--top-k", type=int, default=5)
    p.add_argument("--model", help="LiteLLM model string, e.g. ollama/qwen3:4b or gpt-4o-mini "
                                   "(default: $EVAL_METRICS_MODEL)")
    p.add_argument("--api-base", help="endpoint URL, e.g. a remote Ollama or OpenAI-compatible "
                                      "server (default: $EVAL_METRICS_API_BASE)")
    p.add_argument("--api-key", help="API key; prefer the provider's env var (OPENAI_API_KEY, ...)")
    p.add_argument("--no-llm", action="store_true", help="use only the dictionary ranking")
    p.add_argument("--show-section", action="store_true",
                   help="print exactly what the LLM is sent (the Experiments section, or the "
                        "paper body if it has none, with page markers and tables) and exit")
    p.add_argument("--verbose", action="store_true",
                   help="also print the supporting sentence or table location; dictionary scores when available")
    args = p.parse_args(argv)
    if args.top_k < 1:
        p.error("--top-k must be >= 1")
    try:
        content = extract_paper(args.pdf)
    except (FileNotFoundError, PDFReadError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.show_section:
        print(model_input(content))
        return 0
    result = select_metrics(content, args.top_k, args.model, args.api_base,
                            args.api_key, use_llm=not args.no_llm)
    if result.reason:
        print(f"note: {result.reason}", file=sys.stderr)
    if args.verbose and result.scores is not None:
        for s in result.scores:
            where = ", ".join(f"{loc} x{n}" for loc, n in s.where.most_common())
            print(f"{s.name}\tscore={s.score}\t{where}\te.g. {s.example!r}")
            _print_evidence(s.evidence)
    elif args.verbose:
        for name in result.names:
            print(name)
            _print_evidence(result.evidence.get(name,[]))
    else:
        for name in result.names:
            print(name)
    if args.verbose:
        for name, where in result.locations.items():
            if where:
                shown = ", ".join(f"{k}={v!r}" for k, v in where.items() if k != "quote")
                print(f"  location of {name}: {shown}")
        for r in result.rejections:
            print(f"  rejected {r.name!r}: {r.reason} ({r.detail})")
    return 0


def _print_evidence(evidence):
    for item in evidence:
        if not item.reported:
            continue
        where=f"section={item.section}"
        if item.page is not None:
            where+=f", page={item.page}"
        if item.table:
            where+=f", table={item.table}"
        if item.row is not None or item.column is not None:
            where+=f", row={item.row}, column={item.column}"
        print(f"  evidence: {where}; {item.basis}; {item.text!r}")


if __name__ == "__main__":
    sys.exit(main())
