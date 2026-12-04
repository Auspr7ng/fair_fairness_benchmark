"""JSON reading and atomic file writes; no metric interpretation or agent calls."""

import json
import os
import tempfile
from pathlib import Path


def read_json(file_path: str | Path):
    """Read JSON data; the record layer validates its shape and values."""
    with Path(file_path).open("r", encoding="utf-8") as stream:
        return json.load(stream)


def write_json(record: dict, file_path: str | Path, overwrite: bool = False) -> None:
    """Atomically save JSON, refusing to replace an existing file by default."""
    path = Path(file_path)
    # Finish serialization before touching the destination; an interrupted
    # temporary write leaves the last complete record available to readers.
    payload = json.dumps(record, indent=4, allow_nan=False)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary, path)
        else:
            # Atomic create-if-absent: do not race a separate exists check.
            os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
