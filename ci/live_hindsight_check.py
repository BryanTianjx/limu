"""Live Hindsight integration smoke: health, list, create, verify, cleanup."""

import os
import uuid

from memassure.providers.hindsight.client import HindsightClient


def main() -> int:
    base_url = os.environ.get("HINDSIGHT_URL", "http://127.0.0.1:8888")
    client = HindsightClient(base_url=base_url)
    health = client.health()
    if health.get("status") != "healthy":
        print(f"unhealthy: {health}")
        return 1
    banks = client.list_banks()
    if not isinstance(banks, list):
        print(f"unexpected list_banks type: {type(banks)}")
        return 1

    bank_id = "ci-smoke-" + uuid.uuid4().hex[:12]
    ok = 0
    cleaned = False
    try:
        client.create_bank(bank_id, mission="MemAssure CI smoke")
        if not client.bank_exists(bank_id):
            print(f"created bank not visible: {bank_id}")
            ok = 1
        else:
            print(
                f"live Hindsight OK: status=healthy banks={len(banks)} "
                f"created={bank_id}"
            )
    except Exception as exc:  # noqa: BLE001
        print(f"live check failed: {type(exc).__name__}: {exc}")
        ok = 1
    finally:
        try:
            if client.bank_exists(bank_id):
                client._request("DELETE", client._bank_path(bank_id))
                cleaned = True
                print(f"cleaned up {bank_id}")
        except Exception as exc:  # noqa: BLE001
            print(f"cleanup failed for {bank_id}: {type(exc).__name__}: {exc}")
            ok = 1
    if ok == 0 and cleaned:
        print("cleanup=ok")
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
