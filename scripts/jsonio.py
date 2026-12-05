"""UTF-8 JSON I/O; callers own their format, fallback and validation policies."""
import json
import os
from pathlib import Path
from uuid import uuid4


_RAISE = object()


def read_json(path, default=_RAISE):
    """Read UTF-8 JSON. Only callers supplying a default tolerate I/O or decode errors."""
    try:
        with open(path, encoding="utf-8") as source:
            return json.load(source)
    except (OSError, ValueError):
        if default is _RAISE:
            raise
        return default


def write_json_atomic(path, data, *, compact=False, indent=None, ensure_ascii=False,
                      allow_nan=False, sort_keys=False, newline=False, default=None,
                      create_dirs=True, mode=0o600, sync=False):
    """Replace only a complete JSON file; return the encoded byte count.

    mode is the temporary file creation mode (the process umask still applies).
    sync is for callers requiring a durable file and directory entry. A create-only
    archive witness must use its own link-based publication rather than this function.
    """
    target = Path(path)
    if create_dirs:
        target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.name}.tmp-{uuid4().hex}")
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
            json.dump(data, output, ensure_ascii=ensure_ascii, indent=indent, sort_keys=sort_keys,
                      allow_nan=allow_nan, default=default, separators=(",", ":") if compact else None)
            if newline:
                output.write("\n")
            output.flush()
            size = os.fstat(output.fileno()).st_size
            if sync:
                os.fsync(output.fileno())
        os.replace(temp, target)
        if sync and os.name == "posix":
            directory = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return size
    finally:
        temp.unlink(missing_ok=True)
