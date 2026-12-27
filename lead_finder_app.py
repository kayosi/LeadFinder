"""Backwards-compatible entry point. The application now lives in the `leadfinder` package;
`python lead_finder_app.py` still starts it."""
import sys

from manage import main

if __name__ == "__main__":
    sys.exit(main(["run"]))
