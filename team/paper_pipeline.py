"""Run paper -> metric names -> initialized JSON without needing an agent server."""
import argparse
import json
from pathlib import Path

from team.eval_metrics_tool.metric_extractor import extract_paper
from team.eval_metrics_tool.metric_selector import select_metrics
from team.eval_metrics_tool.pdf_reader import PDFReadError
from team.initialize_metrics_record_tool import initialize_metrics_record_with_sources
from team.insert_into_record_tool import MetricsRecord


def run_pipeline(paper, output, *, metrics=None, model=None, use_llm=True,
                 top_k=5, row_label=None, overwrite=False, dataset=None,
                 condition=None, locations=None):
    """Persist one record with each value's evidence; return provenance separately.

    Discovered metrics pass their verified source locations to the
    initializer, which reads those table cells or quotes directly. Supplied
    ``locations`` ({metric: {page, table, row, column, dataset, condition,
    quote}}) do the same for supplied metric names.
    """
    rejected = []
    if metrics is None:
        content = extract_paper(str(paper))
        if not any(section.text.strip() for section in content.sections):
            raise ValueError("No extractable PDF text; OCR or a text PDF is required")
        selection = select_metrics(content, top_k=top_k, model=model, use_llm=use_llm)
        metrics, source, note = selection.names, selection.source, selection.reason
        found = {name: where for name, where in selection.locations.items() if where}
        locations = {**found, **(locations or {})}
        rejected = [{"name": r.name, "reason": r.reason, "detail": r.detail}
                    for r in selection.rejections]
    else:
        source, note = 'supplied', None
    if not metrics:
        raise ValueError("No metric names found; supply --metric names or review PDF extraction")
    result = initialize_metrics_record_with_sources(
        str(paper), metrics=metrics, row_label=row_label, dataset=dataset,
        condition=condition, locations=locations or None)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    MetricsRecord(result.values, evidence=result.sources).save_json(output, overwrite=overwrite)
    summary = {'record': str(output), 'source': source, 'note': note, 'metrics': result.values,
               'unresolved': [name for name, value in result.values.items() if value is None]}
    if result.sources:
        summary['evidence'] = result.sources
    if result.unresolved:
        summary['unresolved_reasons'] = result.unresolved
    if rejected:
        summary['rejected'] = rejected
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paper', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--metric', action='append', dest='metrics')
    parser.add_argument('--model')
    parser.add_argument('--no-llm', action='store_true')
    parser.add_argument('--top-k', type=int, default=5)
    parser.add_argument('--row-label')
    parser.add_argument('--dataset', help='only read values for this dataset')
    parser.add_argument('--condition', help='only read values for this experimental condition')
    parser.add_argument('--locations', type=Path,
                        help='JSON file mapping metric names to source locations')
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args(argv)
    try:
        locations = json.loads(args.locations.read_text(encoding='utf-8')) if args.locations else None
        result = run_pipeline(args.paper, args.output, metrics=args.metrics, model=args.model,
                              use_llm=not args.no_llm, top_k=args.top_k,
                              row_label=args.row_label, overwrite=args.overwrite,
                              dataset=args.dataset, condition=args.condition, locations=locations)
    except (OSError, ValueError, TypeError, KeyError, PDFReadError) as exc:
        parser.exit(1, f'error: {exc}\n')
    print(json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
