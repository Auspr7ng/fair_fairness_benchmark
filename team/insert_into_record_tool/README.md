
# Insert Into Record Tool

## Overview

This tool is part of the Fair Fairness Benchmark (FFB) VIP team's evaluation-metrics workflow.

It provides a Python interface for updating, validating, saving, and loading evaluation metric records created by the team's `initialize_metrics_record_tool`.

The tool also integrates with the team's LangChain/Ollama agent, allowing a local Qwen model to request updates to an active evaluation metrics record.

The tool does not calculate evaluation metrics or train machine-learning models. It manages existing metric values.

## Features

- Update values of previously initialized metrics
- Validate metric names and numerical values
- Reject unknown metrics and invalid values
- Save metric records to JSON files
- Load and validate previously saved records
- Prevent accidental overwriting of existing JSON files
- Integrate with the team's existing metric record initializer
- Expose metric updates through a LangChain-compatible tool
- Support agent-initiated updates with local Ollama/Qwen

## Project Structure

```text
team/
├── agent/
│   └── basic_agent.py
└── insert_into_record_tool/
    ├── __init__.py
    ├── insert_into_record.py
    ├── record_validator/
    │   ├── __init__.py
    │   └── validation.py
    ├── record_storage/
    │   ├── __init__.py
    │   └── storage.py
    ├── record_updater/
    │   ├── __init__.py
    │   └── records.py
    ├── __main__.py
    ├── langchain_tool.py
    ├── README.md
    └── tests/
        ├── test_insert_into_record.py
        ├── test_components.py
        └── test_langchain_tool.py
```

The repository root also contains a local `metrics_record.json` file when a sample or active metrics record has been created. This file is ignored by Git.

### Component responsibilities

- `record_validator/validation.py`: `validate_metric`, `validate_value`, and `validate_record`
  check names, finite numeric values, and record structure. Initial records may
  contain `None`; updates require a number. Validating a record returns a copy.
- `record_storage/storage.py`: `read_json` reads JSON data; `write_json` serializes it and saves
  through a temporary file. Replacement is atomic, and ordinary saves refuse
  to overwrite an existing file. The record layer validates loaded data.
- `record_updater/records.py`: `MetricsRecord` updates existing entries and delegates checking
  and file operations to those components. `update_record_file` coordinates
  load, update, and save for the chosen file.
- `insert_into_record.py`: compatibility imports for the original module path.
- `langchain_tool.py`: agent-facing read/update tools bound to the selected file,
  plus the existing default-file compatibility tool.
- `__main__.py`: command-line arguments and JSON output.

Each component is a subpackage with explicit exports, following the extractor's component-folder layout. These are internal components of one record-updater package. The public imports
`from team.insert_into_record_tool import MetricsRecord, update_record_file`
and the original `insert_into_record` module imports continue to work.

## Requirements

- Python 3.10 or newer for the record-management implementation
- Python 3.12 for the current agent environment
- The core updater uses only the Python standard library; PDF initialization needs the evaluation-metrics dependencies
- LangChain tool dependencies
- Ollama and the `qwen3:4b` model for live agent execution

Install the existing project dependencies from the repository root:

```bash
python -m pip install -r team/eval_metrics_tool/requirements.txt
python -m pip install -r team/agent/requirements.txt
```

Activate the agent virtual environment if it already exists:

```bash
source .venv-agent/bin/activate
```

## Core Python Usage

All examples should be executed from the repository root.

### 1. Create a metrics record

```python
from team.insert_into_record_tool import MetricsRecord

record = MetricsRecord({
    "Accuracy": 92.0,
    "F1": None,
    "Demographic Parity": 10.5
})
```

The record contains metric names as keys and numerical values as values.

`None` indicates that a metric does not yet have an assigned value.

The numbers shown in these examples are illustrative and are not verified FFB research results.

### 2. Update an existing metric

```python
record.insert_into_record("F1", 0.87)

print(record.record)
```

Expected output:

```python
{
    "Accuracy": 92.0,
    "F1": 0.87,
    "Demographic Parity": 10.5
}
```

Updates modify the record held in memory.

Only previously initialized metric names can be updated.

### 3. Save the record to JSON

```python
record.save_json("metrics.json")
```

This creates a JSON file containing the current metric values.

By default, the tool does not overwrite an existing file.

To intentionally overwrite an existing file:

```python
record.save_json("metrics.json", overwrite=True)
```

### 4. Load an existing record

```python
loaded = MetricsRecord.load_json("metrics.json")

print(loaded.record)
```

The loaded record is validated before it can be used.

### 5. Integration with the existing initializer

The tool works with records returned by Team 2's `initialize_metrics_record_tool`.

```python
from team.initialize_metrics_record_tool import initialize_metrics_record
from team.insert_into_record_tool import MetricsRecord

initialized = initialize_metrics_record(
    "paper.pdf",
    ["Accuracy", "F1"]
)

record = MetricsRecord(initialized)

record.insert_into_record("F1", 0.90)

record.save_json("updated_metrics.json")
```

This demonstrates how an initialized paper-metrics record can be updated and saved.

The initializer uses heuristic extraction, so its reported values may require manual verification against the paper.

### 6. Store and correct values with their evidence

Each value can carry where the paper reports it, so a later reader can check it
and a correction keeps value and source consistent.

```python
record = MetricsRecord(
    {"Accuracy": 85.1},
    evidence={"Accuracy": {"page": 6, "table": "Table 2", "row": "ERM", "column": "Adult / Acc"}},
)
record.insert_into_record("Accuracy", 84.9, evidence={
    "page": 6, "table": "Table 2", "row": "Ours", "column": "Adult / Acc",
    "note": "initializer read the baseline row"})
record.entries()   # {"Accuracy": {"value": 84.9, "page": 6, "table": "Table 2", "row": "Ours", ...}}
```

Evidence fields: `source`, `method`, `page` (positive integer), `table`, `row`,
`column`, `dataset`, `condition`, `group`, `caption`, `quote`, `section`, `note`
(text up to 1,000 characters). Unknown fields are rejected. Supplied evidence
replaces the old evidence; changing a value without evidence removes the old
evidence, since it described the previous value. Value and evidence are
validated before anything changes and saved in one atomic replacement.

A record with evidence is saved as the flat metric dictionary plus a reserved
`"__evidence__"` key; records without evidence keep the original flat form, and
older files load unchanged. `"__evidence__"` cannot be used as a metric name.

```bash
python -m team.insert_into_record_tool record.json Accuracy 84.9 --page 6 --table "Table 2" --row Ours
```

`team.paper_pipeline` saves the initializer's sources as evidence, and
`show_current_record` returns `"evidence"` next to `"metrics"`.

## Validation and Error Handling

The tool validates metric names and numerical values before updating records.

| Situation | Behavior |
| --- | --- |
| Existing metric with valid numeric value | Updates the record |
| Unknown metric name | Raises `KeyError` |
| Empty or whitespace-only metric name | Raises `ValueError` |
| Non-numeric value | Raises `TypeError` |
| Boolean value | Raises `TypeError` |
| NaN or infinity | Raises `ValueError` |
| Missing JSON file | Raises `FileNotFoundError` |
| Malformed JSON file | Raises `JSONDecodeError` |
| Invalid values in loaded record | Raises `TypeError` or `ValueError` |
| Saving to an existing file without overwrite permission | Raises `FileExistsError` |
| Evidence with an unknown field or invalid page | Raises `ValueError` |
| Evidence that is not a dictionary, or text fields that are not text | Raises `TypeError` |
| Evidence for a metric not in the record | Raises `KeyError` |

Only initialized metric names can be updated. The tool does not automatically introduce new metrics into a record.

## LangChain Agent Integration

The metrics record updater is exposed to LangChain through:

`team/insert_into_record_tool/langchain_tool.py`

The `update_metric_record` tool accepts two arguments:

- `metric`: the name of an existing evaluation metric
- `value`: the new numerical value

The selected-record `update_metric` tool also accepts an optional `evidence`
object (`page`, `table`, `row`, `column`, `dataset`, `condition`, `quote`,
`note`), saved together with the value.

When invoked, the tool:

1. Checks whether an active metrics record exists.
2. Loads the record from `metrics_record.json` in the repository root.
3. Validates the metric name and numerical value.
4. Calls the existing `MetricsRecord.insert_into_record()` implementation.
5. Saves the updated record to JSON.
6. Returns a success message or an error message.

The tool uses the original record-management implementation rather than duplicating its validation and insertion logic.

### LangChain tool registration

`build_agent(record_path)` registers `show_current_record`, `update_metric`,
and `initialize_current_record` for one explicitly selected JSON record,
alongside `list_reproduction_scripts` and `find_eval_metrics`.
The record path is selected by the caller, not by model tool arguments.
The original `update_metric_record` wrapper remains available for direct calls
using `metrics_record.json` at the repository root.

### Create a sample active record

From the repository root:

```bash
python -c 'from team.insert_into_record_tool import MetricsRecord; MetricsRecord({"Accuracy": 92.0, "F1": None}).save_json("metrics_record.json")'
```

This creates an example record.

If the file already exists, `save_json()` raises a `FileExistsError` to prevent accidental overwriting.

### Direct LangChain invocation

The tool can be tested without running Ollama:

```python
from team.insert_into_record_tool.langchain_tool import update_metric_record

result = update_metric_record.invoke({
    "metric": "F1",
    "value": 0.87
})

print(result)
```

Expected response:

```text
Successfully updated F1 to 0.87.
```

### Running the Qwen agent

Start the Ollama server:

```bash
ollama serve
```

In a separate terminal, run:

```bash
ollama list
```

Make sure the `qwen3:4b` model is installed.

If necessary:

```bash
ollama pull qwen3:4b
```

Run the agent from the repository root:

```bash
python -m team.agent.basic_agent --record metrics_record.json --prompt "Show the current record, update F1 to 0.91, then show the saved record"
```

Without `--record`, the reproduction listing and paper-metric extraction tools are exposed. Importing the
agent module does not invoke Ollama. Values in this example are illustrative.

## Testing

The project includes automated tests for both the original record-management implementation and the new LangChain integration.

Run the tests from the repository root:

```bash
python -m unittest discover -s team/insert_into_record_tool/tests -v
python -m unittest discover -s team/agent/tests -v
```

To run the updater, initializer, agent, and pipeline regression tests together:

```bash
.venv/bin/python -m pytest team/insert_into_record_tool/tests team/initialize_metrics_record_tool/tests team/agent/tests team/tests -q
```

Component tests also check original import compatibility, independent record
copies, failed serialization, temporary-file cleanup, failed disk operations,
and preserving the destination when an overwrite is refused. Agent graph tests
use a scripted model; passing them is not evidence of live model performance.

The suites cover core persistence, both LangChain interfaces, and the complete agent graph:

### Core record-management tests

- Updating an existing metric
- Rejecting unknown metrics
- Rejecting string values
- Rejecting NaN values
- Saving and loading JSON records
- Rejecting infinity
- Rejecting Boolean values
- Rejecting empty metric names
- Preserving unrelated metric values
- Handling missing JSON files
- Handling corrupted JSON files
- Rejecting invalid values in loaded records
- Preventing accidental overwrites
- Integrating with the existing metric initializer

### LangChain integration tests

- Successfully updating and persisting a metric through the LangChain wrapper
- Handling a missing active record
- Rejecting updates to unknown metrics
- Rejecting invalid numerical values without modifying the saved record

The integration tests use temporary directories and mocked record paths.

They do not require a running Ollama server.

Separate manual testing is used to confirm that Qwen can select and invoke the tool through the LangChain agent.

## Current Limitations

- Only existing metric names can be updated.
- The active record must already exist before the LangChain update tool is invoked.
- Each agent instance uses one explicitly selected JSON record.
- Updates are stored in memory until saved.
- The tool validates numerical values but does not independently verify their scientific accuracy.
- JSON saves use atomic file creation/replacement. Concurrent read-modify-write
  updates are not locked and can overwrite one another's changes.
- The live agent requires Ollama and an available local Qwen model.
- The demonstration is not yet an interactive user interface.
- The current workflow does not automatically reproduce ML experiments.

## Remaining Work

The core record updater and initial LangChain integration have been implemented.

Potential future improvements include:

1. Supporting concurrent updates to multiple records.
2. Testing the existing paper-initialization agent connection with live models.
3. Evaluating tool selection with live models; automated graph tests use a scripted model.
4. Adding locking or another strategy for concurrent updates.
5. Adding a conversational interface beyond the command-line prompt.

## Team Workflow

This tool accepts records produced by `initialize_metrics_record_tool`.

`MetricsRecord` validates updates and handles JSON persistence without importing PDF extraction dependencies.

The LangChain wrapper exposes that interface to the local Qwen agent, which can invoke the updater when explicitly requested.

This provides a foundation for integrating research-paper metric extraction, record initialization, record updating, and future experiment reproduction workflows.
