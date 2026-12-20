"""SDK smoke: construct the default client and produce a report offline."""

import json


def main() -> int:
    from memassure.sdk import MemAssure

    client = MemAssure()
    report = client.generate_report()
    assert isinstance(report, dict), type(report)
    assert report.get("schema_version"), report
    assert report.get("overall_result"), report
    print(
        "sdk smoke OK: "
        + json.dumps(
            {
                "schema_version": report["schema_version"],
                "overall_result": report["overall_result"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
