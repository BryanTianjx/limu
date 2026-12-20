"""Verify the shared PEP 420 namespace after installing all five distributions."""

import memassure

assert memassure.__file__ is None, memassure.__file__

from memassure.core.domain.check import CheckResult
from memassure.apps.cli import main
from memassure.providers.hindsight.adapter import HindsightProvider
from memassure.sdk import MemAssure
from memassure.mcp import MemAssureMCPServer

assert CheckResult.PASS.value == "PASS"
assert callable(main)
assert callable(HindsightProvider)
assert callable(MemAssure)
assert callable(MemAssureMCPServer)
print("PEP 420 namespace sharing OK")
