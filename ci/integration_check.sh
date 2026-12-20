#!/usr/bin/env bash
# G2 interface contract: adapter contracts, entrypoint consistency, and an
# offline SDK smoke that exercises the default composition root.
set -u

unset PYTHONPATH VIRTUAL_ENV
source ci/gate.sh
export EVIDENCE_DIR="${EVIDENCE_DIR:-ci-evidence/integration-contract}"

gate adapter-contracts uv run pytest tests/test_adapter_contracts.py tests/negative/test_p0_contract.py -q
gate entrypoint-consistency uv run pytest tests/test_entrypoint_consistency.py -q
gate sdk-smoke uv run python ci/sdk_smoke.py

summary