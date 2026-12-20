"""E1 aggregate: per-language pooled metrics + gate G1 verdict.

Reads the raw per-repo results from validation_v2_e1.py and e1_pins.json,
pools counts (micro-average over mapped edges), and evaluates the
preregistered G1 trigger: TS cross-file precision < 60%.
Rust intra/cross splits from rust-analyzer SCIP are flagged unreliable
(all caller-attributed edges classify cross-file; see DEVIATIONS.md) —
Rust is pooled on 'all' only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

LANG = {
    "zod": "typescript", "trpc": "typescript", "axios": "typescript", "preact": "typescript",
    "gin": "go", "chi": "go",
    "axum": "rust", "clap": "rust",
    "click": "python", "rich": "python",
}


def pool(rows: list[dict], split: str) -> dict:
    tp = sum(r["metrics"][split]["tp"] for r in rows)
    c = sum(r["metrics"][split]["colmena_edges"] for r in rows)
    o = sum(r["metrics"][split]["oracle_edges"] for r in rows)
    return {
        "tp": tp, "colmena_edges": c, "oracle_edges": o,
        "precision": (tp / c) if c else None,
        "recall": (tp / o) if o else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    raw = json.loads(Path(args.raw).read_text(encoding="utf-8"))["results"]
    pins = json.loads(Path(args.pins).read_text(encoding="utf-8"))
    by_lang: dict[str, list[dict]] = {}
    per_repo = []
    for r in raw:
        lang = LANG[r["repo"]]
        by_lang.setdefault(lang, []).append(r)
        per_repo.append({
            "repo": r["repo"], "language": lang,
            "pin": pins.get(r["repo"], {}),
            "functions_mapped": r["functions_mapped"],
            "functions_total": r["functions_total"],
            "colmena_edges_mapped": r["metrics"]["all"]["colmena_edges"],
            "oracle_edges_mappable": r["oracle_edges_mappable"],
            "ghost_caller_rate": r["ghost_caller_rate_of_mapped"],
            "precision_all": r["metrics"]["all"]["precision"],
            "recall_all": r["metrics"]["all"]["recall"],
            "precision_intra": r["metrics"]["intra"]["precision"],
            "recall_intra": r["metrics"]["intra"]["recall"],
            "precision_cross": r["metrics"]["cross"]["precision"],
            "recall_cross": r["metrics"]["cross"]["recall"],
            "bootstrap_ci95": r["bootstrap_ci95"],
            "oracle": r["oracle"],
        })
    languages = {}
    for lang, rows in sorted(by_lang.items()):
        entry = {
            "repos": sorted(r["repo"] for r in rows),
            "all": pool(rows, "all"),
            "intra": pool(rows, "intra"),
            "cross": pool(rows, "cross"),
        }
        if lang == "rust":
            entry["split_reliable"] = False
            entry["note"] = (
                "rust-analyzer SCIP caller attribution classifies all "
                "extracted edges cross-file in this run; intra/cross "
                "split not reliable (see DEVIATIONS.md). 'all' only."
            )
        languages[lang] = entry
    ts_cross_p = languages["typescript"]["cross"]["precision"]
    g1 = {
        "gate": "G1 (TS cross-file precision < 0.60 triggers scoped TS resolution)",
        "ts_pooled_cross_precision": ts_cross_p,
        "triggered": bool(ts_cross_p is not None and ts_cross_p < 0.60),
        "per_repo_ts_cross_precision": {
            r["repo"]: r["precision_cross"] for r in per_repo if r["language"] == "typescript"
        },
    }
    out = {
        "experiment": "E1",
        "claim_label": "powered (10-repo matrix, PREREGISTRATION-v2 E1)",
        "seed": raw[0]["seed"] if raw else None,
        "per_repo": per_repo,
        "languages_pooled": languages,
        "gate_G1": g1,
        "method_notes": [
            "Edges mapped by (file, qualified-name suffix); ambiguous mappings excluded and counted.",
            "Oracle edges: SCIP occurrences with local callable callees; caller = smallest containing definition body (SCIP positions only).",
            "Local/external/noncallable callee occurrences excluded from oracle edges and counted in per-repo oracle info.",
            "Precision/recall denominators are the mappable subsets; mapping coverage reported per repo.",
        ],
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("TS pooled cross precision:", ts_cross_p, "G1 triggered:", g1["triggered"])
    print("wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
