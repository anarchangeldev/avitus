"""Entry point of `rodokmen` and `python -m rodokmen`."""

import os
import sys

from rodokmen.system import SYSTEM


def main() -> None:
    SYSTEM.use_utf8()
    folder, name = os.path.split(sys.argv[0])
    if os.path.basename(folder).startswith("shell-"):  # a copy of this program that stands in for curl or Python
        from rodokmen.net.shell_env import stand_in

        sys.exit(stand_in(name, sys.argv[1:]))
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
