from __future__ import annotations

import sys
from typing import Sequence

from .core import configure_ffmpeg


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    configure_ffmpeg()
    if not args or args[0] == "--gui":
        if args:
            args = args[1:]
        from .gui import main as gui_main
        return gui_main(args)
    from .cli import main as cli_main
    return cli_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
