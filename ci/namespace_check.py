"""Verify the shared PEP 420 namespace after installing all five distributions."""

import limu

assert limu.__file__ is None, limu.__file__

from limu.core.domain.check import CheckResult
from limu.apps.cli import main
from limu.providers.hindsight.adapter import HindsightProvider
from limu.sdk import LIMU
from limu.mcp import LIMUMCPServer

assert CheckResult.PASS.value == "PASS"
assert callable(main)
assert callable(HindsightProvider)
assert callable(LIMU)
assert callable(LIMUMCPServer)
print("PEP 420 namespace sharing OK")
