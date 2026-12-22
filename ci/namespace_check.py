"""Verify the shared PEP 420 namespace after installing all five distributions."""

import limu

assert limu.__file__ is None, limu.__file__

from limu.core.domain.check import CheckResult
from limu.apps.cli import main
from limu.providers.hindsight.adapter import HindsightProvider
from limu.sdk import MemAssure
from limu.mcp import MemAssureMCPServer

assert CheckResult.PASS.value == "PASS"
assert callable(main)
assert callable(HindsightProvider)
assert callable(MemAssure)
assert callable(MemAssureMCPServer)
print("PEP 420 namespace sharing OK")
