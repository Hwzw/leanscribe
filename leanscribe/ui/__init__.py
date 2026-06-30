"""LeanScribe live-trace UI (Streamlit).

`leanscribe-ui` (this launcher) shells out to `streamlit run app.py`. Equivalent to:

    streamlit run leanscribe/ui/app.py

Needs the `ui` extra:  pip install -e '.[ui]'   (or '.[all]').
"""
from __future__ import annotations

import os
import subprocess
import sys


def app_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")


def main() -> None:
    """Console-script entrypoint for `leanscribe-ui`. Extra CLI args pass through to streamlit."""
    try:
        import streamlit  # noqa: F401
    except Exception:
        sys.stderr.write(
            "LeanScribe UI needs Streamlit. Install it with:\n"
            "    pip install -e '.[ui]'   (or '.[all]')\n")
        raise SystemExit(1)
    cmd = [sys.executable, "-m", "streamlit", "run", app_path(), *sys.argv[1:]]
    raise SystemExit(subprocess.call(cmd))


if __name__ == "__main__":
    main()
