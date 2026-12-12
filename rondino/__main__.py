"""Entry point for `python3 -m rondino`."""

from __future__ import annotations

import sys

from rondino.application import RondinoApplication


def main() -> int:
    app = RondinoApplication()
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
