"""Read secrets from the environment or from a mounted secret file."""

import logging
import os
from pathlib import Path
from typing import Optional

_logger = logging.getLogger(__name__)


def read_secret(name: str) -> Optional[str]:
    """Return the secret `name`, or None when there is none.

    The value comes from the variable itself or else from the file that `<name>_FILE` points to
    (Docker's secrets convention). An empty variable counts as unset, since the image sets
    API_TOKEN=''. The value is never logged, and `<name>_FILE` only when it is an absolute path:
    anything else may be a secret pasted into the wrong variable.
    """
    value = os.getenv(name)
    path = os.getenv(f"{name}_FILE")

    if value:
        if path:
            _logger.warning("Both %s and %s_FILE are set; using %s and ignoring the file", name, name, name)
        return value
    if not path:
        return None

    shown = path if os.path.isabs(path) else "(not an absolute path, value not shown)"
    try:
        # utf-8-sig drops the byte order mark some editors add, which strip() would keep.
        content = Path(path).read_text(encoding="utf-8-sig").strip()
    except OSError as e:
        _logger.error("Could not read %s_FILE %s: %s", name, shown, e.strerror)
        return None
    except UnicodeDecodeError:
        # The exception text quotes a byte of the file, so it stays out of the log.
        _logger.error("Could not read %s_FILE %s: the content is not UTF-8 text", name, shown)
        return None

    problem = None
    if not content:
        problem = "is empty"
    # A key with a line break in it is refused as an HTTP header, by an error that quotes the key.
    elif any(char.isspace() or not char.isprintable() for char in content):
        problem = "holds whitespace or control characters inside the value"
    if problem:
        _logger.error("%s_FILE %s %s", name, shown, problem)
        return None
    _logger.info("Read %s from %s_FILE %s", name, name, shown)
    return content
