"""Entry point of `rodokmen` and `python -m rodokmen`."""

import sys

from rodokmen.system import SYSTEM


def main() -> None:
    SYSTEM.use_utf8()
    if sys.argv[1:] == ["brake", "guard"]:  # runs before every command of Claude: without loading the application
        from rodokmen.net import guard

        guard.main()
        return
    if sys.argv[1:] == ["brake", "guard", "--browser"]:
        from rodokmen.net import browser_guard

        browser_guard.main()
        return
    from rodokmen.cli import main as cli

    cli()


if __name__ == "__main__":
    main()
