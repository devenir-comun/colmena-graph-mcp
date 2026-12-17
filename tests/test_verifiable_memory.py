"""Contract and store tests for optional verifiable minimal memory."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from infra.memory.verifiable_store import (
    FailureRecord,
    FileRef,
    RuleRecord,
    VerifiableRuleStore,
    estimate_token_cost,
)


def _tftp_failure(**overrides) -> dict:
    data = {
        "failure_id": "fail-0001",
        "signature": "tests/test_invoice.py::test_total::AssertionError",
        "evidence_kind": "TEST_FAIL_TO_PASS",
        "commit": {"sha": "abcdef1234567", "subject": "fix invoice total"},
        "parent_commit": {"sha": "1234567890abc", "subject": "parent"},
        "test": {
            "nodeid": "tests/test_invoice.py::test_total",
            "file": "tests/test_invoice.py",
        },
        "files": [{"path": "billing/invoice.py"}, {"path": "billing/tax.py"}],
        "exit_code_before": 1,
        "exit_code_after": 0,
    }
    data.update(overrides)
    return data


def _valid_rule(rule_id: str = "mem-abc123", text: str = "Check invoice rounding invariants.") -> RuleRecord:
    failure = FailureRecord.model_validate(_tftp_failure())
    return RuleRecord(
        id=rule_id,
        text=text,
        scope="billing",
        provenance=[failure],
        token_cost=estimate_token_cost(text),
    )


def test_models_enforce_provenance_and_verified_signals():
    failure = FailureRecord.model_validate(_tftp_failure())
    assert failure.evidence_kind == "TEST_FAIL_TO_PASS"

    with pytest.raises(ValidationError):
        FailureRecord.model_validate(_tftp_failure(evidence_kind="LLM_CLAIM"))
    with pytest.raises(ValidationError):
        FailureRecord.model_validate(_tftp_failure(exit_code_after=1))
    with pytest.raises(ValidationError):
        FailureRecord.model_validate(_tftp_failure(exit_code_before=0))
    with pytest.raises(ValidationError):
        FailureRecord.model_validate(_tftp_failure(parent_commit=None))
    with pytest.raises(ValidationError):
        FailureRecord.model_validate(_tftp_failure(unexpected="field"))

    with pytest.raises(ValidationError):
        RuleRecord(
            id="mem-no-prov", text="Rule without provenance.", scope="billing",
            provenance=[], token_cost=5,
        )
    with pytest.raises(ValidationError):
        RuleRecord(
            id="mem-bad-stats", text="Rule with invalid stats.", scope="billing",
            provenance=[failure], token_cost=5, times_injected=1, times_applied=2,
        )
    with pytest.raises(ValidationError):
        FileRef(path="../escape.py")

    revert_failure = FailureRecord.model_validate({
        "failure_id": "fail-revert",
        "signature": "revert:fix-abc",
        "evidence_kind": "REVERT",
        "commit": {"sha": "abcdef1234567"},
        "revert_of": {"sha": "1234567890abc"},
        "test": {"nodeid": "tests/test_x.py::test_x", "file": "tests/test_x.py"},
        "files": [{"path": "billing/invoice.py"}],
    })
    assert revert_failure.evidence_kind == "REVERT"
    with pytest.raises(ValidationError):
        FailureRecord.model_validate({
            "failure_id": "fail-revert-bad",
            "signature": "revert:bad",
            "evidence_kind": "REVERT",
            "commit": {"sha": "abcdef1234567"},
            "test": {"nodeid": "tests/test_x.py::test_x", "file": "tests/test_x.py"},
            "files": [{"path": "billing/invoice.py"}],
        })


def test_store_roundtrip_lookup_budget_injection_and_application(tmp_path: Path):
    store_path = tmp_path / "data" / "memory" / "rules.json"
    store = VerifiableRuleStore(store_path)
    rule_a = store.ingest_signal(
        "Check invoice rounding invariants.", _tftp_failure(),
        scope="billing", rule_id="mem-billing",
    )
    rule_b = store.ingest_signal(
        "Verify daily report aggregation and timezone boundaries.",
        _tftp_failure(
            failure_id="fail-0002",
            signature="tests/test_report.py::test_daily",
            files=[{"path": "reports/daily.py"}],
        ),
        scope="reports", rule_id="mem-reports",
    )
    assert store_path.is_file()
    assert store.stats()["rule_count"] == 2

    reloaded = VerifiableRuleStore(store_path)
    assert {r.id for r in reloaded.list_rules()} == {rule_a.id, rule_b.id}

    found = reloaded.lookup(files=["billing/invoice.py"], limit=5)
    assert [r.id for r in found] == ["mem-billing"]
    assert found[0].times_injected == 1
    assert found[0].last_used_at

    by_sig = reloaded.lookup(signatures=["tests/test_report.py::test_daily"])
    assert [r.id for r in by_sig] == ["mem-reports"]
    assert reloaded.lookup(files=["missing/none.py"]) == []

    too_small = reloaded.lookup(
        scope="billing", token_budget=1, record_injection=False
    )
    assert too_small == []

    applied = reloaded.record_application(["mem-billing"])
    assert applied[0].times_applied == 1
    with pytest.raises(ValueError):
        reloaded.record_application(["mem-billing"])
    with pytest.raises(ValueError):
        reloaded.record_application(["missing-rule"])

    # Persistence keeps counters.
    final = VerifiableRuleStore(store_path)
    assert final.get_rule("mem-billing").times_injected == 1
    assert final.get_rule("mem-billing").times_applied == 1
    assert final.get_rule("mem-reports").token_cost == rule_b.token_cost


def test_prune_by_wasted_tokens_and_max_rules(tmp_path: Path):
    store = VerifiableRuleStore(tmp_path / "rules.json")
    store.ingest_signal(
        "Unused expensive invariant for billing calculations.", _tftp_failure(),
        scope="billing", rule_id="mem-wasted",
    )
    store.ingest_signal(
        "Check report aggregation boundaries.",
        _tftp_failure(
            failure_id="fail-0002",
            signature="report_sig",
            files=[{"path": "reports/daily.py"}],
        ),
        scope="reports", rule_id="mem-used",
    )
    for _ in range(3):
        store.lookup(scope="billing")
        store.lookup(scope="reports")
    store.record_application(["mem-used"])
    result = store.prune(min_injections_unapplied=3)
    assert result["removed"] == ["mem-wasted"]
    assert result["kept_count"] == 1
    assert result["pruned_wasted_token_cost"] > 0
    assert [r.id for r in store.list_rules()] == ["mem-used"]

    for i in range(3):
        store.ingest_signal(
            f"Rule number {i} for scoped validation of reports.",
            _tftp_failure(
                failure_id=f"fail-cap-{i}",
                signature=f"sig-{i}",
                files=[{"path": f"reports/mod_{i}.py"}],
            ),
            scope="reports", rule_id=f"mem-cap-{i}",
        )
    store.lookup(scope="reports")  # inject all four including mem-used already applied
    store.record_application(["mem-used"])
    capped = store.prune(min_injections_unapplied=99, max_rules=2)
    assert capped["kept_count"] == 2
    assert "mem-used" in {r.id for r in store.list_rules()}


def test_cli_memory_ingest_lookup_apply_prune(tmp_path: Path, capsys):
    from scripts import colmena_cli as cli

    repo = tmp_path / "repo"
    repo.mkdir()
    signal_path = tmp_path / "signal.json"
    signal_path.write_text(json.dumps({
        "rule_text": "Check invoice rounding invariants.",
        "scope": "billing",
        "failure": _tftp_failure(),
        "rule_id": "mem-cli",
    }), encoding="utf-8")

    assert cli.main(["memory", "ingest", "--path", str(repo), "--input", str(signal_path)]) == 0
    ingested = json.loads(capsys.readouterr().out)
    assert ingested["id"] == "mem-cli"
    assert ingested["provenance"][0]["evidence_kind"] == "TEST_FAIL_TO_PASS"

    assert cli.main([
        "memory", "lookup", "--path", str(repo), "--file", "billing/invoice.py",
    ]) == 0
    looked = json.loads(capsys.readouterr().out)
    assert looked["rules"][0]["id"] == "mem-cli"
    assert looked["rules"][0]["times_injected"] == 1

    assert cli.main([
        "memory", "apply", "--path", str(repo), "--rule-id", "mem-cli",
    ]) == 0
    applied = json.loads(capsys.readouterr().out)
    assert applied["applied"][0]["times_applied"] == 1

    for _ in range(2):
        assert cli.main(["memory", "lookup", "--path", str(repo), "--scope", "billing"]) == 0
        capsys.readouterr()

    waste_path = tmp_path / "waste.json"
    waste_path.write_text(json.dumps({
        "rule_text": "Wasted expensive rule that never gets applied.",
        "scope": "waste",
        "rule_id": "mem-waste",
        "failure": _tftp_failure(
            failure_id="fail-waste",
            signature="waste_sig",
            files=[{"path": "waste/mod.py"}],
        ),
    }), encoding="utf-8")
    assert cli.main(["memory", "ingest", "--path", str(repo), "--input", str(waste_path)]) == 0
    capsys.readouterr()
    for _ in range(3):
        assert cli.main(["memory", "lookup", "--path", str(repo), "--scope", "waste"]) == 0
        capsys.readouterr()
    assert cli.main([
        "memory", "prune", "--path", str(repo), "--min-injections", "3",
    ]) == 0
    pruned = json.loads(capsys.readouterr().out)
    assert pruned["removed"] == ["mem-waste"]
    assert cli.main(["memory", "list", "--path", str(repo)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [rule["id"] for rule in listed["rules"]] == ["mem-cli"]

    bad_signal = tmp_path / "bad.json"
    bad_signal.write_text(json.dumps({
        "rule_text": "Unverified rule should fail.",
        "failure": _tftp_failure(evidence_kind="LLM_CLAIM"),
    }), encoding="utf-8")
    assert cli.main(["memory", "ingest", "--path", str(repo), "--input", str(bad_signal)]) == 1
    assert "failed" in capsys.readouterr().err
