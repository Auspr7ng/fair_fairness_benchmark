# eval_metrics_tool

A set of small tools that together extract the most important evaluation metrics a research paper PDF reports.
The tool sends the paper's Experiments section to an LLM, or the whole paper
body (minus References) when no Experiments heading is found. Any provider works through [LiteLLM](https://docs.litellm.ai/docs/providers),
including local models via Ollama. No API key ships with this project; bring
your own, or use a local model. If no model is set or the call fails, it falls
back to a deterministic, rule-based dictionary ranking.

## Install

```bash
pip install -r requirements.txt        # runtime: pdfplumber (MIT), litellm (MIT), python-dotenv (BSD)
pip install -r requirements-dev.txt    # adds pytest, reportlab for tests
```

## Choosing a model

`model` / `--model` is a LiteLLM model string. It defaults to the
`EVAL_METRICS_MODEL` environment variable. LiteLLM reads keys from each
provider's usual environment variable.

| Provider | Model string | Setup |
|---|---|---|
| Ollama (local) | `ollama/qwen3:4b` | `ollama pull qwen3:4b`; no key. Remote host: `--api-base http://host:11434` |
| OpenAI | `gpt-4o-mini` | `OPENAI_API_KEY` |
| Anthropic | `anthropic/claude-haiku-5-5` | `ANTHROPIC_API_KEY` |
| Any OpenAI-compatible server (LM Studio, vLLM, ...) | `openai/<model>` | `--api-base http://host:port/v1` |

`--api-base` also defaults to `EVAL_METRICS_API_BASE`. You can pass `--api-key`,
but environment variables keep keys out of your shell history.

### Settings in a `.env` file

All of these variables (`EVAL_METRICS_MODEL`, `EVAL_METRICS_API_BASE`, provider
keys) can go in a `.env` file instead of your shell:

```bash
cp .env.example ../../.env     # repo root; already git-ignored
```

The tool loads the nearest `.env` found by walking up from the current
directory, then from the package folder. Precedence, highest first: the
`--model` / `--api-base` / `--api-key` flags (or Python arguments), then
variables already set in your shell, then `.env`. Never commit `.env`; commit
changes to `.env.example` instead.

## Usage

```python
from team.eval_metrics_tool.metric_extractor import extract_eval_metrics
extract_eval_metrics("paper.pdf", top_k=5, model="ollama/qwen3:4b")  # ["F1 score", "Accuracy"]
extract_eval_metrics("paper.pdf", use_llm=False)                     # dictionary only
```

Returns metric names, most important first, or `[]` if none are found. LLM
results use the paper's own wording (they are not normalized). The dictionary
fallback returns canonical names. When the tool falls back, it issues a
`UserWarning` that says why. Raises `FileNotFoundError` for a missing file and
`team.eval_metrics_tool.pdf_reader.PDFReadError` for a file that is not a readable PDF.

Canonical names preserve important distinctions: `Top-1 Error` and
`Top-5 Error` are separate from accuracy; `Average Precision` (AP) is separate
from `mAP` (mean average precision). No numeric conversion is performed.

```bash
python -m team.eval_metrics_tool.metric_extractor paper.pdf --model ollama/qwen3:4b   # one metric per line
python -m team.eval_metrics_tool.metric_extractor paper.pdf --show-section            # print the text sent to the LLM
python -m team.eval_metrics_tool.metric_extractor paper.pdf --no-llm --verbose        # dictionary: + score and where found
```

Run both from the repository root.

## How it works

### The tools

Each pipeline step is its own package in this folder, and each can be imported
and used by itself, for example
`from team.eval_metrics_tool.pdf_reader import read_pdf`.

| Tool | Input → output | Main functions |
|---|---|---|
| `pdf_reader/` | PDF file → text and tables of each page (ruled and borderless), with captions and header rows; table cells tied to their row label and column header | `read_pdf`, `table_cells` |
| `section_splitter/` | Pages → `PaperContent`: sections, page offsets, plus tables tagged by the section they appear in | `build_paper`, `split_sections` |
| `section_selector/` | `PaperContent` → the bounded, annotated text sent to the LLM | `model_input`, `llm_text`, `strip_bibliography` |
| `llm_metric_finder/` | Text → metrics from an LLM, each with cited evidence and location | `ask_llm_detailed`, `ask_llm`, `resolve_model` |
| `metric_matcher/` | String → metric mentions found with the dictionary, paper-defined abbreviations, and alternative spellings | `find_metrics`, `resolve_metric_name`, `learn_abbreviations` |
| `metric_ranker/` | `PaperContent` → metrics scored by where they appear, plus every rejected mention and its reason | `analyze_metrics`, `rank_metrics` |
| `metric_selector/` | `PaperContent` → final names, their source, evidence, verified locations, and rejection reasons | `select_metrics` |
| `metric_extractor/` | PDF file → final names, by running all of the above; also the command line | `extract_eval_metrics`, `extract_paper` |

```text
PDF ─ pdf_reader ─ section_splitter ─┬─ section_selector ─ llm_metric_finder ─┐
                                     │                                        ├─ metric_selector ─ names
                                     └─ metric_ranker (metric_matcher) ───────┘
```

`metric_extractor` connects these steps, and `metric_selector` holds the one
LLM-or-dictionary decision used by the Python API, command line, and agent.

LLM path:

1. `pdf_reader` and `section_splitter` read the paper (below).
2. `section_selector` builds the model input (`model_input`). It starts with the
   Experiments section: the text under headings that `section_splitter` classifies
   as results. Besides "Experiments" / "Results" / "Evaluation", these include
   variants such as "Experimental Study", "Empirical Analysis", "Ablation Studies",
   "Performance Comparison", letter-spaced small caps ("E XPERIMENTS"), and
   numbered topic titles with a results word ("5 Benchmarking Current Fairness
   Methods", "6 Additional Findings"). Without such a heading, the body is sent
   minus References; Related Work keeps only lines about the paper's own results.
   Then come every table outside References/Related Work, rendered with its
   caption and column headers next to the values, and paragraphs elsewhere that
   discuss a table. Bibliography-like runs of lines are removed wherever they
   appear. `[page N]` and `[Section: ...]` markers let the model cite locations.
   The input is capped at 40,000 characters (`EVAL_METRICS_MAX_CHARS` overrides); tables get up to
   35% of that. If the PDF has no text at all, the dictionary fallback is used.
3. `llm_metric_finder` asks the model for a JSON array of objects, one per metric:
   its name, a verbatim quote, and where it is reported (page, table, row,
   column, dataset, value). It parses the last usable array, ignoring `<think>`
   blocks and example arrays; plain string arrays still work. An array with no
   usable names is an error, so the dictionary fallback runs. It asks for
   temperature 0. Models that reject that setting (Claude 5, OpenAI reasoning
   models) run at their default instead of failing.
4. `metric_selector` checks every proposal before rejecting it: (a) alternative
   spellings ("Equalized Odds Difference (EOD) ↓" → EOD, Equalized Odds) and
   abbreviations the paper defines against the dictionary ranking's evidence;
   (b) the cited quote, looked up in the paper (exactly, or with 85% of its words
   in one window) and checked with the same negation / other-work / training /
   procedure rules; (c) the cited table and column. Each rejection keeps a reason
   code (`negated`, `other_work`, `training_only`, `procedure`, `unconfirmed`,
   `not_found`, `evidence_not_found`, ...) in `MetricSelection.rejections`. If every
   name is rejected, it explains why and falls back to the dictionary. Raw model
   wording is retained for supported names; unsupported aliases are not silently
   changed into a different metric.

Dictionary fallback:

1. `pdf_reader` reads page text with pdfplumber. The word gap is set
   relative to font size (`X_TOLERANCE_RATIO`), because pdfplumber's fixed
   default glues words together in tightly set papers. Tables come from two
   detectors: pdfplumber's grid detector for ruled tables, and an aligned-words
   detector for borderless ("booktabs") tables: runs of lines whose words split
   into columns at gaps wider than 0.9 font heights, with numbers in the body.
   Each table keeps its caption ("Table 2: ..."), position, and header row count
   (`PdfPage.table_info`). `table_cells` turns rows into cells that carry their
   column header path ("Adult / Acc"), row labels, and group row, spreading
   spanning headers across the columns they cover.
   `section_splitter` then splits the text into sections by heading heuristics
   (above, plus Related Work, Method, Conclusion, References, appendices).
   Numbered subsections inherit their parent ("5.1 Model" under "5 Experiments"
   stays results), and a numbered title that continues the numbering ("3 Fairness
   Definitions" after "2 Related Work") starts a new section, so Related Work no
   longer swallows the rest of the paper. Lines that repeat on three or more
   pages (running heads) are never headings. Each table is tagged with the
   section where its caption or first row appears in the page text.
   Unrecognised text falls into an "other" section.
2. `metric_matcher` finds metric mentions using `metrics_dictionary.py`. Matches use
   word boundaries; when patterns overlap the longest wins ("Top-1 accuracy" is
   not also "Accuracy"). Short ambiguous acronyms (EM, IS, R2, AP, ...) are
   case-sensitive and count in running text only when a number follows
   ("EM = 85.2", "EM 85 on SQuAD"), or anywhere in a table. Abbreviations the
   paper defines ("Statistical Parity Difference (SPD)") are learned and count
   anywhere in that paper. Similar metrics stay distinct: AP vs mAP, IoU vs
   mIoU, Top-1 error vs accuracy, TPR vs recall-style names.
3. `metric_ranker` reads sentences (wrapped lines are joined and hyphenation
   undone) and excludes clear negations, other-work claims (numbered and
   author-year citations, "proposed by ..."), training-only uses (losses,
   regularizers, constraints, fine-tuning), experimental procedure (tuning,
   model selection, early stopping, thresholds), and explicitly described
   background. A value shortly after a metric ("improves accuracy from 85.1 to
   87.3") counts as reported use. A Title Case name outside the dictionary that
   ends in a measurement word and is directly given a value ("Quantum
   Consistency Index of 0.80") is a candidate too. `analyze_metrics` also returns
   every rejected mention with its reason. Each accepted mention retains
   its clause or table location (page, table label, row label, column header)
   in `MetricScore.evidence`. Reported-use evidence
   sorts before unconfirmed background mentions; within each group, sort by
   weighted score and then name. `metric_selector` returns only candidates with
   `reported=True`, so repeated weak mentions cannot win or fill the result list.
   Weights live in the `WEIGHTS` dict at the top of
   `metric_ranker/scoring.py` (heuristic, meant to be tuned):

   | Where | Weight |
   |---|---|
   | Table header / column (or row) label | 5 |
   | Table cell, caption ("Table 1: ...") | 3 |
   | Abstract | 3 |
   | Experiments / Results / Evaluation | 2 |
   | Anywhere else | 1 |
   | References, Related Work (text and tables) | 0 |

Extraction and scoring are separate: `rank_metrics(PaperContent(...))` and
`experiments_section(PaperContent(...))` work on plain strings and lists, so most
tests need no PDFs. LLM tests use a fake `litellm` module (`tests/conftest.py`),
so they need no network or key.

### Inspecting supporting evidence

`select_metrics(content, use_llm=False).evidence` maps returned names to
`MetricEvidence` records. Each includes source text, matched wording, section,
basis, and (for a detected table) page, table label, row and column indexes,
row label, and column header. The same mapping is available for supported model
results. `MetricSelection.locations` gives one verified location per name for
the record initializer, and `MetricSelection.rejections` lists every rejected
model name with its reason code, the spellings tried, and the model's cited
evidence; `rejection_summary()` counts reasons. Set
`EVAL_METRICS_REJECTION_LOG=/path/rejections.jsonl` to append each rejection as
one JSON line, for finding recurring errors across papers. `--verbose` prints
evidence, locations, and rejections; `--show-section` prints the exact model input.
`rank_metrics` / `rank_pdf` also expose unconfirmed candidates for inspection;
normal `extract_eval_metrics` output filters those candidates out.

Reported-use support includes a reporting statement, a nearby value, a table
with values, or non-excluded results/caption context. These are language rules,
not a proof of ownership or correctness. Clause splitting prevents a negation
about one metric from automatically rejecting a later positive clause.

## Adding a metric

Append a `MetricSpec` to `METRICS` in `metric_matcher/metrics_dictionary.py`.
Patterns are regexes without word boundaries (added automatically):

- `patterns`: case-insensitive, for full names ("mean squared error").
- `cs_patterns`: case-sensitive, for distinctive acronyms ("BLEU").
- `context_patterns`: case-sensitive and context-gated, for short or ambiguous acronyms.

When adding a metric, add an alias case for the new pattern to `tests/test_matcher.py`.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest          # from team/eval_metrics_tool/
```

The tests build small PDFs with reportlab and replace `litellm` with a fake, so
they need no network, API key or local model. They also never read your `.env`.

## Known limitations

- The LLM path is only as good as the model. Small local models may miss
  metrics or list ones from other papers. Use `--show-section` to check what it saw.
- When a paper has an Experiments heading, the LLM sees that section plus all
  tables and table discussion. Metrics reported only in the abstract are missed.
- Input is capped at 40,000 characters, which still exceeds the default context
  window of small local models (Ollama defaults to a few thousand tokens); raise
  the model's context or set `EVAL_METRICS_MAX_CHARS`. Long papers lose
  their least important text first (context, then tail of the body).
- Models that reject temperature 0 (Claude 5, OpenAI reasoning models) can
  return slightly different lists on different runs.

- Scanned / image-only PDFs are not supported (no OCR); they yield `[]`.
- Two-column layouts may scramble text order, which can break heading and caption detection.
- Borderless tables are found from word alignment. Tables beside two-column
  prose, tables with very tight column gaps, and rotated tables can be missed or
  split; their text still counts as prose. Multi-line cells become separate rows.
- Table text also appears in the page text, so table mentions are partly counted twice.
- Metrics referred to only by symbols or nonstandard names are missed.
- Words like "precision" or "recall" in a non-metric sense can still slip through despite basic filters.
- Evidence and relevance checks are heuristic. Unusual negation, attribution,
  and PDF reading order can cause false positives or false negatives. Results
  context is an inference of reported use, not a guarantee. Inspect the cited
  evidence; a live model is still not independently verified by these rules.
- Section detection is heading-regex based and imperfect; a missed "Related Work" heading means its metrics count.
  Unnumbered topic headings are recognised only when they contain a strong
  results word (experiment, results, evaluation, benchmark, findings, ablation).
- Quote verification tolerates small differences (85% of words); a model that
  paraphrases heavily will have its evidence rejected (`evidence_not_found`).

### Shared extraction decision

`select_metrics(content, ...)` owns the LLM-or-dictionary choice for the Python
API, CLI, and paper agent tool. Its result includes names, source, fallback
reason, and dictionary scores (for verbose CLI output). An empty successful LLM
result stays empty; only an unavailable or failed model triggers fallback.
