"""Flat, strictly validated verifiable memory store.

Only deterministic signals (TEST_FAIL_TO_PASS or REVERT) can create rules, and every
rule must carry full provenance: Rule -> Failure -> Commit -> Test -> Files.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EvidenceKind = Literal["TEST_FAIL_TO_PASS", "REVERT"]


def estimate_token_cost(text: str) -> int:
    """Cheap deterministic token estimate used for injection budgeting/pruning."""
    return max(1, (len(text) + 3) // 4)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def _normalize_rel_path(value: str) -> str:
    normalized = value.replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if not normalized or normalized.startswith("/") or normalized.startswith("~"):
        raise ValueError("path must be repository-relative")
    if ".." in normalized.split("/"):
        raise ValueError("path must not contain '..'")
    return normalized


class CommitRef(_StrictModel):
    sha: str = Field(min_length=7, max_length=40, pattern=r"^[0-9a-fA-F]+$")
    subject: str = Field(default="", max_length=200)


class FileRef(_StrictModel):
    path: str = Field(min_length=1, max_length=500)

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        return _normalize_rel_path(value)


class TestRef(_StrictModel):
    nodeid: str = Field(min_length=1, max_length=1000)
    file: str = Field(min_length=1, max_length=500)

    @field_validator("file")
    @classmethod
    def _validate_file(cls, value: str) -> str:
        return _normalize_rel_path(value)


class FailureRecord(_StrictModel):
    failure_id: str = Field(min_length=6, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")
    signature: str = Field(min_length=1, max_length=500)
    evidence_kind: EvidenceKind
    commit: CommitRef
    test: TestRef
    files: list[FileRef] = Field(min_length=1, max_length=50)
    parent_commit: CommitRef | None = None
    revert_of: CommitRef | None = None
    exit_code_before: int | None = None
    exit_code_after: int | None = None

    @model_validator(mode="after")
    def _validate_signal(self) -> "FailureRecord":
        if self.evidence_kind == "TEST_FAIL_TO_PASS":
            if self.parent_commit is None:
                raise ValueError("TEST_FAIL_TO_PASS requires parent_commit")
            if self.parent_commit.sha == self.commit.sha:
                raise ValueError("TEST_FAIL_TO_PASS commit must differ from parent_commit")
            if self.exit_code_before is None or self.exit_code_after is None:
                raise ValueError("TEST_FAIL_TO_PASS requires exit_code_before and exit_code_after")
            if self.exit_code_before == 0:
                raise ValueError("TEST_FAIL_TO_PASS requires a non-zero failing exit_code_before")
            if self.exit_code_after != 0:
                raise ValueError("TEST_FAIL_TO_PASS requires exit_code_after == 0")
        else:
            if self.revert_of is None:
                raise ValueError("REVERT requires revert_of commit")
            if self.revert_of.sha == self.commit.sha:
                raise ValueError("REVERT revert_of must differ from revert commit")
        return self


class RuleRecord(_StrictModel):
    id: str = Field(min_length=3, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
    text: str = Field(min_length=10, max_length=500)
    scope: str = Field(default="", max_length=300)
    provenance: list[FailureRecord] = Field(min_length=1, max_length=50)
    token_cost: int = Field(ge=1, le=100000)
    times_injected: int = Field(default=0, ge=0)
    times_applied: int = Field(default=0, ge=0)
    created_at: str = Field(default="", max_length=64)
    last_used_at: str | None = Field(default=None, max_length=64)
    active: bool = True

    @model_validator(mode="after")
    def _validate_stats(self) -> "RuleRecord":
        if self.times_applied > self.times_injected:
            raise ValueError("times_applied cannot exceed times_injected")
        return self

    def wasted_token_cost(self) -> int:
        return self.token_cost * max(0, self.times_injected - self.times_applied)


class VerifiableRuleStore:
    """Single-file flat store with in-memory indexes by id, scope, file and signature."""

    SCHEMA_VERSION = 1

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._rules: dict[str, RuleRecord] = {}
        self._by_file: dict[str, set[str]] = {}
        self._by_signature: dict[str, set[str]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"memory store unreadable: {exc}") from exc
        if not isinstance(payload, dict) or payload.get("schema_version") != self.SCHEMA_VERSION:
            raise ValueError("memory store schema_version mismatch or invalid payload")
        rules_payload = payload.get("rules")
        if not isinstance(rules_payload, list):
            raise ValueError("memory store rules must be a list")
        for item in rules_payload:
            if not isinstance(item, dict):
                raise ValueError("memory store rule entry must be an object")
            rule = RuleRecord.model_validate(item)
            if rule.id in self._rules:
                raise ValueError(f"duplicate rule id in memory store: {rule.id}")
            self._rules[rule.id] = rule
        self._rebuild_indexes()

    def _rebuild_indexes(self) -> None:
        by_file: dict[str, set[str]] = {}
        by_signature: dict[str, set[str]] = {}
        for rule in self._rules.values():
            for failure in rule.provenance:
                by_signature.setdefault(failure.signature, set()).add(rule.id)
                for file_ref in failure.files:
                    by_file.setdefault(file_ref.path, set()).add(rule.id)
        self._by_file = by_file
        self._by_signature = by_signature

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "rules": [
                self._rules[rule_id].model_dump(mode="json")
                for rule_id in sorted(self._rules)
            ],
        }
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def add_rule(self, rule: RuleRecord | dict[str, Any]) -> RuleRecord:
        record = rule if isinstance(rule, RuleRecord) else RuleRecord.model_validate(rule)
        if record.id in self._rules:
            raise ValueError(f"rule already exists: {record.id}")
        self._rules[record.id] = record
        self._rebuild_indexes()
        self._persist()
        return record

    def ingest_signal(
        self,
        rule_text: str,
        failure: FailureRecord | dict[str, Any],
        *,
        scope: str = "",
        rule_id: str | None = None,
    ) -> RuleRecord:
        """Create a rule only from a fully validated deterministic failure signal."""
        failure_record = (
            failure if isinstance(failure, FailureRecord)
            else FailureRecord.model_validate(failure)
        )
        if rule_id is None:
            digest = hashlib.sha256(
                f"{rule_text}|{scope}|{failure_record.signature}|{failure_record.failure_id}".encode()
            ).hexdigest()[:12]
            rule_id = f"mem-{digest}"
        now = datetime.now(timezone.utc).isoformat()
        record = RuleRecord(
            id=rule_id,
            text=rule_text,
            scope=scope,
            provenance=[failure_record],
            token_cost=estimate_token_cost(rule_text),
            times_injected=0,
            times_applied=0,
            created_at=now,
            last_used_at=None,
            active=True,
        )
        return self.add_rule(record)

    def _candidate_ids(
        self,
        scope: str | None = None,
        files: list[str] | None = None,
        signatures: list[str] | None = None,
    ) -> set[str]:
        candidates = {rid for rid, rule in self._rules.items() if rule.active}
        if scope:
            prefix = scope.rstrip("/") + "/"
            candidates &= {
                rid for rid in candidates
                if self._rules[rid].scope == scope or self._rules[rid].scope.startswith(prefix)
            }
        if files:
            matched: set[str] = set()
            for file_name in files:
                matched |= self._by_file.get(_normalize_rel_path(file_name), set())
            candidates &= matched
        if signatures:
            matched_sig: set[str] = set()
            for signature in signatures:
                matched_sig |= self._by_signature.get(signature, set())
            candidates &= matched_sig
        return candidates

    def _touch_used(self, rule_id: str, now: str | None = None) -> None:
        rule = self._rules[rule_id]
        stamp = now or datetime.now(timezone.utc).isoformat()
        self._rules[rule_id] = RuleRecord.model_validate(
            {**rule.model_dump(mode="json"), "last_used_at": stamp}
        )

    def lookup(
        self,
        *,
        scope: str | None = None,
        files: list[str] | None = None,
        signatures: list[str] | None = None,
        limit: int = 5,
        token_budget: int | None = None,
        record_injection: bool = True,
    ) -> list[RuleRecord]:
        if limit <= 0:
            return []
        if token_budget is not None and token_budget <= 0:
            return []
        candidates = self._candidate_ids(scope=scope, files=files, signatures=signatures)
        ordered_ids = sorted(
            candidates,
            key=lambda rid: (
                -((self._rules[rid].times_applied + 1) / (self._rules[rid].times_injected + 1)),
                self._rules[rid].token_cost,
                rid,
            ),
        )
        selected: list[str] = []
        spent = 0
        for rid in ordered_ids:
            rule = self._rules[rid]
            if len(selected) >= limit:
                break
            if token_budget is not None and spent + rule.token_cost > token_budget:
                continue
            selected.append(rid)
            spent += rule.token_cost
        if record_injection and selected:
            now = datetime.now(timezone.utc).isoformat()
            for rid in selected:
                rule = self._rules[rid]
                updated = rule.model_copy(update={
                    "times_injected": rule.times_injected + 1,
                    "last_used_at": now,
                })
                self._rules[rid] = RuleRecord.model_validate(updated.model_dump(mode="json"))
            self._persist()
        return [self._rules[rid] for rid in selected]

    def record_application(self, rule_ids: list[str]) -> list[RuleRecord]:
        if not rule_ids:
            return []
        for rid in rule_ids:
            if rid not in self._rules:
                raise ValueError(f"unknown rule id: {rid}")
            rule = self._rules[rid]
            if rule.times_applied >= rule.times_injected:
                raise ValueError(f"rule {rid} cannot be applied before injection")
        now = datetime.now(timezone.utc).isoformat()
        for rid in rule_ids:
            rule = self._rules[rid]
            updated = rule.model_copy(update={
                "times_applied": rule.times_applied + 1,
                "last_used_at": now,
            })
            self._rules[rid] = RuleRecord.model_validate(updated.model_dump(mode="json"))
        self._persist()
        return [self._rules[rid] for rid in rule_ids]

    def prune(
        self,
        *,
        min_injections_unapplied: int = 3,
        max_rules: int | None = None,
    ) -> dict[str, Any]:
        removed: list[str] = []
        for rid in sorted(self._rules):
            rule = self._rules[rid]
            if rule.times_injected >= min_injections_unapplied and rule.times_applied == 0:
                removed.append(rid)
        pruned_cost = sum(
            self._rules[rid].token_cost * self._rules[rid].times_injected
            for rid in removed
        )
        for rid in removed:
            del self._rules[rid]
        if max_rules is not None and max_rules >= 0 and len(self._rules) > max_rules:
            ranked = sorted(
                self._rules.values(),
                key=lambda r: (-r.times_applied, r.token_cost, r.id),
            )
            keep = {rule.id for rule in ranked[:max_rules]}
            extra = sorted(rid for rid in self._rules if rid not in keep)
            removed.extend(extra)
            for rid in extra:
                pruned_cost += self._rules[rid].token_cost * self._rules[rid].times_injected
                del self._rules[rid]
        self._rebuild_indexes()
        self._persist()
        return {
            "removed": removed,
            "removed_count": len(removed),
            "kept_count": len(self._rules),
            "pruned_wasted_token_cost": pruned_cost,
        }

    def list_rules(self) -> list[RuleRecord]:
        return [self._rules[rid] for rid in sorted(self._rules)]

    def get_rule(self, rule_id: str) -> RuleRecord | None:
        return self._rules.get(rule_id)

    def stats(self) -> dict[str, Any]:
        rules = list(self._rules.values())
        return {
            "rule_count": len(rules),
            "active_count": sum(1 for rule in rules if rule.active),
            "total_token_cost": sum(rule.token_cost for rule in rules),
            "total_injections": sum(rule.times_injected for rule in rules),
            "total_applications": sum(rule.times_applied for rule in rules),
            "file_index_size": len(self._by_file),
            "signature_index_size": len(self._by_signature),
        }
