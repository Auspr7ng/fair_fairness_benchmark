# Initialize metrics record

Create a record of evaluation metrics and initialize it from values reported in
a paper. This tool uses the team's `eval_metrics_tool` to recognize metric names,
then ranks nearby numbers in text and tables. It returns a Python dictionary
such as `{"F1": 0.87, "Accuracy": 92.0}`. Missing or ambiguous values remain
`None` for later review. It does not run the paper's experiments.

## Setup

From the repository root, use Python 3.10 or newer:

```bash
python -m pip install -r team/eval_metrics_tool/requirements.txt
```

## Python API

```python
from team.eval_metrics_tool.metric_extractor import extract_eval_metrics
from team.initialize_metrics_record_tool import initialize_metrics_record
from team.insert_into_record_tool import MetricsRecord

names = extract_eval_metrics("paper.pdf", top_k=5)
record = initialize_metrics_record("paper.pdf", names)
managed_record = MetricsRecord(record)
managed_record.insert_into_record("F1", 0.87)  # fill or correct one entry
```

`initialize_metrics_record("paper.pdf", top_k=5)` discovers metric names itself.
For later updates, use `MetricsRecord` from `insert_into_record_tool` as above.
The existing `insert_eval_metric(record, metric, value)` name remains available
as a compatibility adapter to that updater and still modifies and returns the
same dictionary. It now applies the updater's validation: updates must be finite
numbers, not booleans, strings, or `None`. Initialization can still leave missing
values as `None`. Failed updates leave the supplied dictionary unchanged.

It also accepts a UTF-8 `.txt` paper, aliases such as `"F1-score"`, and an
optional `row_label="Ours"` to restrict extraction to a table row. For the FFB
paper's Table 4, `row_label="Bank Age"` selects that dataset and sensitive
attribute, including when PDF extraction leaves the table as plain text.
The course-task spelling `Initialize_metrics_record()` and the name
`create_eval_metrics_record()` are aliases of the same function.

### Datasets, conditions, and source locations

Result tables usually report one metric for several methods, datasets, and
conditions. Each table value is read with its column header path ("COMPAS /
Acc"), row label ("Ours"), group row, and caption, so a call can say which
result it wants:

```python
from team.initialize_metrics_record_tool import initialize_metrics_record_with_sources

result = initialize_metrics_record_with_sources(
    "paper.pdf", ["Accuracy", "ΔDP"], row_label="Ours", dataset="COMPAS")
result.values      # {"Accuracy": 65.8, "Demographic Parity": 0.02}
result.sources     # {"Accuracy": {"page": 6, "table": "Table 2", "row": "Ours",
                   #               "column": "COMPAS / Acc", "dataset": "COMPAS", ...}}
result.unresolved  # why any value is None, e.g. "ambiguous: 65.8 and 84.9 ..."
```

A caption counts as naming a dataset only when no header, row label, or group
row in the table names it ("Results on Adult and COMPAS" covers every column).

`locations` maps a metric to where the paper reports it, as cited by the metric
selector or an agent: a dict with any of `page`, `table`, `row`, `column`,
`dataset`, `condition`, `quote`, and `value`, a `SourceLocation`, or a
`MetricEvidence`. The value is then read directly from that table cell or
quote. A `value` given with a location only chooses among the numbers found
there; a number that does not appear in the paper is never stored. If the
location is ambiguous or empty, the general crawl below is used.

```python
initialize_metrics_record("paper.pdf", ["Accuracy"], locations={
    "Accuracy": {"table": "Table 2", "row": "Ours", "column": "Adult / Acc"}})
```

`create_eval_metrics_record` / `initialize_metrics_record` accept the same
`dataset`, `condition`, and `locations` options and return only the values.
Metric names are resolved through their spellings ("Acc (%)", "F1-score" →
dictionary names); custom names are kept as given.

## Command line

```bash
python -m team.initialize_metrics_record_tool paper.pdf --top-k 5
python -m team.initialize_metrics_record_tool paper.pdf --metric F1 --metric Accuracy
python -m team.initialize_metrics_record_tool paper.pdf --metric F1 --row-label Ours
python -m team.initialize_metrics_record_tool paper.pdf --metric Accuracy --metric F1 --row-label "Bank Age"
```

The command prints JSON. Run it from the repository root.

## Selection rules and limits

For each metric, the tool first reads any cited location, then gathers
candidate values from every section of the paper and from ruled and borderless
tables. It scores proximity to the metric name, direct
metric/value statements, result wording, references to the proposed method,
table alignment, and repeated independent mentions. Baselines, citations,
improvement amounts, and likely years or sample counts reduce a candidate's
score. The weights are in `records.py` and can be overridden with `weights`.

A value is assigned only if it reaches `min_score` and leads the next candidate
by `min_margin`. Percentages keep their printed scale (`92%` becomes `92.0`);
for `87.0 ± 1.2`, the central value is stored. These scores are heuristics,
not probabilities. The function returns one scalar per metric, so papers with
many datasets, models, or metric variants can remain ambiguous. The FFB paper
reports many values per metric across datasets and sensitive attributes; an
unqualified call may therefore return `None` rather than choose an arbitrary
one. Scanned PDFs have no OCR, and complex or scrambled PDF tables may need
manual review.

## Component responsibilities

- `records.py` coordinates validation, paper loading, evidence collection, and
  record creation; its existing public functions remain available.
- `evidence.py` holds shared evidence fields, scoring weights, number syntax,
  and context cues.
- `text_values.py` finds candidate values in prose.
- `table_values.py` finds candidate values in ruled tables and selected
  plain-text table rows.
- `value_ranking.py` combines evidence and ranks candidate values.

This split preserves the extraction rules, thresholds, output format, and
the update adapter that delegates to `insert_into_record_tool`.

## Running tests

The tests use the optional development dependencies (including ReportLab):

```bash
python -m pip install -r team/eval_metrics_tool/requirements-dev.txt
python -m unittest discover -s team/initialize_metrics_record_tool/tests -v
```
