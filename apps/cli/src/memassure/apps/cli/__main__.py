"""``python -m memassure.apps.cli`` entry point.

The console script ``memassure`` calls
:func:`memassure.apps.cli.main` directly. This module exists so that the
package can also be run as a module, which is how the negative tests
invoke the CLI without depending on the script being installed.
"""

from __future__ import annotations

import sys

from . import main

if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main(sys.argv[1:]))
