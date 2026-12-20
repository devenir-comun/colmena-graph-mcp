"""E3b task manifest (consolidation Phase D): multi-hop subsample of E3.

Reuses the frozen E3 manifest tasks (same construction, same ground
truth) restricted to multi-hop categories, with the E3b protocol frozen
before any model call: arms native / colmena-minimal / colmena-curated,
models deepseek-v4.1-flash + muse-ember-1.1 (both opencode-go), reps 3.

Reproduce:
  python scripts/validation_v2_e3b_manifest.py \
    --in docs/validation/v2/e3_task_manifest.json \
    --out docs/validation/v2/e3b_task_manifest.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

MULTIHOP = ("blast_radius", "test_selection", "pr_risk")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    src = json.loads(Path(args.inp).read_text(encoding="utf-8"))
    tasks = [t for t in src["tasks"] if t["category"] in MULTIHOP]
    manifest = {
        "experiment": "E3b",
        "parent_manifest_sha256": src.get("manifest_sha256"),
        "model_protocol": {
            "provider": "OpenCode Go via bundled opencode CLI (run --format json)",
            "models": ["opencode-go/deepseek-v4.1-flash", "opencode-go/muse-ember-1.1"],
            "repetitions_per_task_arm_model": 3,
            "max_turns_cli_default": None,
            "arms": ["native", "colmena-minimal", "colmena-curated", "codegraph-if-preindex-valid"],
            "note": "codegraph arm runs only when its preindex validates (DB present, non-trivial); otherwise NOT_RUN.",
        },
        "counts": {c: sum(1 for t in tasks if t["category"] == c) for c in MULTIHOP},
        "tasks": tasks,
    }
    text = json.dumps(manifest, indent=2, sort_keys=True)
    manifest["manifest_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    print("counts:", manifest["counts"], "total:", len(tasks))
    print("manifest_sha256:", manifest["manifest_sha256"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
