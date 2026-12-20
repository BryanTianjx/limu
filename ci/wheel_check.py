"""Functional smoke test for a clean install of all five distributions."""


def main() -> int:
    from memassure.sdk import MemAssure

    client = MemAssure()
    report = client.generate_report()
    assert isinstance(report, dict), type(report)
    assert report.get("schema_version"), report
    assert report.get("overall_result"), report
    print("full wheel install + import + functional OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
