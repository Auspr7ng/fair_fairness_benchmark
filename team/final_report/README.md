# Team 2 final report verification

This folder contains the completed Word report and the evidence behind its five-paper PDF-tool comparison, collected on December 9, 2026. The original two-model comparison used checkout `0683a0b4b2f24c4e02a9c53ccd59310e6d0c0478`. Expanded component verification and the current-code GPT-OSS rerun used `c50a74120735f321a7f273b506a426e59cd51ecd`, after the record-updater reorganization. The [Team 2 Agent Tools Report](https://docs.google.com/document/d/13-lKQn4_S9xelx5zJVq3WuUZ4o4LLY6qZRKCP0XA7AY/edit) defines the implemented tool inventory checked here.

## Evidence

- `Team_2_Final_Report.docx`: filled course template, including manual PDF checks and remaining limitations.
- `paper_sources.json`: official publisher PDF URLs and SHA-256 hashes. PDF binaries are not committed.
- `tool_results.json`: rule-only `find_eval_metrics`/initializer results for all five PDFs.
- `agent_comparison_results.json`: actual `find_eval_metrics` tool messages from the repository agent using Purdue `gpt-oss:120b` and `qwen3.8:27b`.
- `purdue_model_results.json`: raw `ask_llm` names and the selector's accepted names from the original two-model run.
- `gpt_post_update_results.json`: five live GPT-OSS agent calls against the reorganized checkout, including raw names, tool messages, initialized records, and read-back agreement.
- `component_verification.json`: five-PDF results for the PDF reader, section splitter/selector, matcher, ranker, selector, extractor, initializer, and pipeline; shared synthetic checks for record validation, storage, updater, and agent record wrappers.
- `record_tool_results.json`: initialized records from those ten agent outputs and read-back checks using `show_current_record`.
- `record_update_smoke_test.json`: synthetic-record check that `update_metric` saved a supplied numeric value and rejected an unknown metric. The synthetic value is not a paper result.
- `test_suite_results.txt`: complete `pytest -q team` result on the reorganized checkout: 222 tests and 28 subtests passed.

The two non-null paper values, `75.0` and `5.0`, lack a unique dataset, figure, or experiment condition in the initialized records. The report flags both as unverified.

## Re-run the checks

From the repository root, install the existing extractor requirements and run the deterministic rule-only check:

```bash
python -m pip install -r team/eval_metrics_tool/requirements.txt
python team/final_report/verify_pdf_tools.py --download
```

`--download` saves the five official PDFs under `team/final_report/papers/`, which is ignored by Git's `*.pdf` rule. The script verifies each PDF's SHA-256 before comparing tool outputs to `tool_results.json`. To use PDFs already downloaded elsewhere, pass `--papers-dir /path/to/pdfs` and omit `--download`.

For the full offline component check, install the agent dependencies and run:

```bash
python -m pip install -r team/agent/requirements.txt
python team/final_report/verify_all_tools.py --output /tmp/team2-components.json
python -m pytest -q team
```

`verify_all_tools.py` uses all five PDFs for PDF-related tools and synthetic inputs for record-only tools. Its results should match the committed `component_verification.json` on the checked code version.

For a new live agent run, install the agent requirements plus the OpenAI-compatible client, set your own Purdue GenAI Studio API key in the environment, and choose an output path outside the repository:

```bash
python -m pip install -r team/agent/requirements.txt langchain-openai
python team/final_report/verify_agents.py --output /tmp/team2-agent-recheck.json
```

The agent script reads `GENAI_API_KEY` or `OPENAI_API_KEY`; it does not prompt for, print, or save the key. It uses the documented `https://genai.rcac.purdue.edu/api` endpoint. Model wording and the selector's accepted names may vary between runs, so the saved comparison is a dated observation rather than a strict expected-output fixture.
