"""Launcher kept for backwards compatibility: `python run.py` == `python manage.py run`."""
import sys

from manage import main

if __name__ == "__main__":
    sys.exit(main(["run"]))
