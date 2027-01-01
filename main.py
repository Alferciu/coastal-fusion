"""Start the desktop application; optional commands are available with --help."""

import sys

sys.dont_write_bytecode = True

if __name__ == "__main__":
    # Frozen worker processes must divert before loading Qt or parsing the CLI.
    from multiprocessing import freeze_support

    freeze_support()
    from coastal_fusion.cli import main

    raise SystemExit(main())
