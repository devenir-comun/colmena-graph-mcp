"""One-command reproduction of the headline numbers that ship in-repo.

Runs, in order:

1. MCP ``tools/list`` token cost for the curated (13) and full (18)
   profiles (``scripts/benchmark_mcp_tools_tokens.py``; needs the
   ``bench`` extra for ``tiktoken``).
2. Walk-forward localization vs grep / PageRank baselines
   (``scripts/benchmark_e2e.py``) on local clones. Defaults to this
   repository; pass ``--repo name=path`` (repeatable) for external
   repos, e.g. full clones of click/zod/gin. ``--clone`` is forwarded
   only when you pass it here too.

Usage:
    pip install -e ".[storage,bench]"   # bench=tiktoken, storage=real_ladybug (step 2)
    python scripts/bench_quick.py
    python scripts/bench_quick.py --repo click=/path/to/click --out bench_quick.json

With only ``.[bench]`` installed, token counts still run and the
localization step is reported as skipped (it needs ``real_ladybug``).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _run_json(args: list[str]) -> dict:
    proc = subprocess.run(
        args, cwd=str(ROOT), capture_output=True, text=True, timeout=1800,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-3000:]
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(args)}\n{tail}")
    # Harnesses print progress lines and log lines before the single JSON
    # document on stdout; decode the first JSON object and ignore any
    # trailing non-JSON output.
    start = proc.stdout.find("{")
    if start < 0:
        raise RuntimeError(f"no JSON object in stdout of: {' '.join(args)}")
    obj, _ = json.JSONDecoder().raw_decode(proc.stdout[start:])
    return obj


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo", action="append", default=None, metavar="NAME=PATH",
        help="Local repo for localization (repeatable). Default: this repo.",
    )
    parser.add_argument("--clone", action="store_true", help="Forward --clone to benchmark_e2e")
    parser.add_argument("--commits", type=int, default=35)
    parser.add_argument("--bootstrap-resamples", type=int, default=200)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="colmena_bench_quick_") as td:
        tmp = Path(td)
        tokens_out = tmp / "tools_tokens.json"
        tokens = _run_json([
            sys.executable, str(SCRIPTS / "benchmark_mcp_tools_tokens.py"),
            "--out", str(tokens_out),
        ])
        curated_tokens = tokens.get("curated", {}).get("tokens", {}).get("cl100k_base")
        if curated_tokens is None:
            print(
                "error: tiktoken token counts missing; install the bench "
                "extra first: pip install -e \".[bench]\"",
                file=sys.stderr,
            )
            return 2

        repos = args.repo or [f"colmena={ROOT}"]
        e2e_args = [
            sys.executable, str(SCRIPTS / "benchmark_e2e.py"),
            "--commits", str(args.commits),
            "--bootstrap-resamples", str(args.bootstrap_resamples),
            "--no-mcp",
            "--out", str(tmp / "e2e.json"),
        ]
        for repo in repos:
            e2e_args += ["--repo", repo]
        if args.clone:
            e2e_args.append("--clone")
        try:
            localization = _run_json(e2e_args)
        except RuntimeError as exc:
            if "real_ladybug" not in str(exc):
                raise
            print(
                "warning: localization skipped (needs the [storage] extra); "
                "install with: pip install -e \".[storage,bench]\"",
                file=sys.stderr,
            )
            localization = {
                "repos": {},
                "skipped": "benchmark_e2e requires real_ladybug ([storage] extra)",
            }

    report = {
        "mcp_tools_tokens": tokens,
        "localization_e2e": localization,
    }
    text = json.dumps(report, indent=2, default=str)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
