"""Pure domain structural invariants gate for the code ontology graph.

Zero infra imports. Validates referential integrity and architectural
boundaries before committing a parsed graph to storage.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class InvariantViolation:
    code: str
    severity: str  # "error" | "warning"
    message: str
    node_id: str = ""


@dataclass(frozen=True)
class InvariantReport:
    passed: bool
    violations: list[InvariantViolation] = field(default_factory=list)
    checked_nodes: int = 0
    checked_edges: int = 0

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "checked_nodes": self.checked_nodes,
            "checked_edges": self.checked_edges,
            "violations_count": len(self.violations),
            "violations": [
                {
                    "code": v.code,
                    "severity": v.severity,
                    "message": v.message,
                    "node_id": v.node_id,
                }
                for v in self.violations[:50]
            ],
        }


def validate_graph_invariants(
    nodes: dict[str, dict],
    edges: list[dict],
    core_modules: set[str] | None = None,
    forbidden_core_deps: set[str] | None = None,
) -> InvariantReport:
    """Validate structural invariants on a code graph (nodes + edges).

    Checks:
    - DANGLING_EDGE: every edge endpoint must exist in `nodes`.
    - SELF_CALL: no function calls itself directly.
    - ORPHAN_SYMBOL: every function/class must have a `defined_in` edge to an existing file.
    - CORE_LAYER_VIOLATION: files in `core_modules` must not depend on `forbidden_core_deps`.
    """
    core_mods = core_modules if core_modules is not None else {"core"}
    forbidden_deps = forbidden_core_deps if forbidden_core_deps is not None else {"infra", "app"}
    violations: list[InvariantViolation] = []

    defined_symbols: set[str] = set()

    for edge in edges:
        src = edge.get("from", "")
        dst = edge.get("to", "")
        etype = edge.get("type", "")

        if src not in nodes or dst not in nodes:
            violations.append(
                InvariantViolation(
                    code="DANGLING_EDGE",
                    severity="error",
                    message=f"Edge '{etype}' references missing node ({src} -> {dst})",
                    node_id=src if src not in nodes else dst,
                )
            )
            continue

        if etype == "calls" and src == dst:
            violations.append(
                InvariantViolation(
                    code="SELF_CALL",
                    severity="warning",
                    message=f"Self-call edge on symbol {src}",
                    node_id=src,
                )
            )

        if etype == "defined_in":
            if nodes[dst].get("type") == "file":
                defined_symbols.add(src)

        if etype == "depends_on":
            src_node = nodes[src]
            dst_node = nodes[dst]
            src_mod = src_node.get("module", "")
            dst_mod = dst_node.get("name", "") if dst_node.get("type") == "module" else dst_node.get("module", "")
            if src_mod in core_mods and dst_mod in forbidden_deps:
                violations.append(
                    InvariantViolation(
                        code="CORE_LAYER_VIOLATION",
                        severity="error",
                        message=f"Core file '{src_node.get('name', src)}' depends on forbidden layer '{dst_mod}'",
                        node_id=src,
                    )
                )

    for nid, node in nodes.items():
        if node.get("type") in {"function", "class"} and nid not in defined_symbols:
            violations.append(
                InvariantViolation(
                    code="ORPHAN_SYMBOL",
                    severity="error",
                    message=f"Orphan {node.get('type')} '{node.get('name', nid)}' has no parent file",
                    node_id=nid,
                )
            )

    has_errors = any(v.severity == "error" for v in violations)
    return InvariantReport(
        passed=not has_errors,
        violations=violations,
        checked_nodes=len(nodes),
        checked_edges=len(edges),
    )
