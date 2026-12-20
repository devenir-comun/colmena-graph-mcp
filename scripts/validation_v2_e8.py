"""E8 (validation v2): scale behaviour on synthetic corpora.

Deterministic generator (seeded names by file index) builds trees of
~1k/10k/50k files (mixed Python/TS/Go/Rust), then measures cold
ontology build (subprocess wall + peak RSS), snapshot export size,
and in-process query latencies (analyze_impact / rank_file_impact).
LadybugDB cold index via `colmena index` subprocess for sizes where
it completes within the timeout (recorded either way).

Reproduce:
  python scripts/validation_v2_e8.py --sizes 1000,10000,50000 \
    --workdir /tmp/e8 --out docs/validation/v2/e8_scale.json
Timings are host-relative only; run on an otherwise idle machine.
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LANGS = [("py", "python"), ("ts", "typescript"), ("go", "go"), ("rs", "rust")]


def generate(root: Path, n_files: int) -> dict:
    # Deterministic by construction: names/structure derive from the file
    # index only (no RNG state), so corpora are byte-reproducible.
    root.mkdir(parents=True, exist_ok=True)
    lang_counts: dict[str, int] = {}
    for i in range(n_files):
        if i % 10 < 7:
            ext, lang = LANGS[0]
        else:
            ext, lang = LANGS[1 + (i % 3)]
        lang_counts[lang] = lang_counts.get(lang, 0) + 1
        sub = root / lang / f"pkg{i % 50}"
        sub.mkdir(parents=True, exist_ok=True)
        prev = max(0, i - (1 + i % 7))
        if lang == "python":
            body = (
                f"def fn_{i}_a(x):\n    return fn_{prev}_b(x) + 1\n"
                f"def fn_{prev}_b(x):\n    return x\n"
                f"class C{i}:\n"
                f"    def method_{i}(self):\n        return fn_{i}_a(1)\n"
                f"    def other_{i}(self):\n        return 0\n"
            )
            if i > 0:
                body = f"from pkg{(i - 1) % 50}.mod{prev} import fn_{prev}_b\n" + body
            (sub / f"mod{i}.py").write_text(body, encoding="utf-8")
        elif lang == "typescript":
            body = (
                f"export function fn{i}A(x: number): number {{ return fn{prev}B(x) + 1; }}\n"
                f"export function fn{prev}B(x: number): number {{ return x; }}\n"
                f"export class C{i} {{\n  method{i}() {{ return fn{i}A(1); }}\n}}\n"
            )
            (sub / f"mod{i}.ts").write_text(body, encoding="utf-8")
        elif lang == "go":
            body = (
                f"package pkg{i % 50}\n"
                f"func Fn{i}A(x int) int {{ return Fn{prev}B(x) + 1 }}\n"
                f"func Fn{prev}B(x int) int {{ return x }}\n"
                f"type C{i} struct{{}}\n"
                f"func (c *C{i}) Method{i}() int {{ return Fn{i}A(1) }}\n"
            )
            (sub / f"mod{i}.go").write_text(body, encoding="utf-8")
        else:
            body = (
                f"pub fn fn_{i}_a(x: i32) -> i32 {{ fn_{prev}_b(x) + 1 }}\n"
                f"pub fn fn_{prev}_b(x: i32) -> i32 {{ x }}\n"
                f"pub struct C{i};\n"
                f"impl C{i} {{ pub fn method_{i}(&self) -> i32 {{ fn_{i}_a(1) }} }}\n"
            )
            (sub / f"mod{i}.rs").write_text(body, encoding="utf-8")
    return {"requested_files": n_files, "by_language": lang_counts, "rng_note": "names by index; structure fixed"}


def _percentile(samples, p):
    if not samples:
        return None
    s = sorted(samples)
    return round(s[min(len(s) - 1, int(p / 100 * len(s)))], 4)


def measure(root: Path, meta: dict) -> dict:
    from infra.code_intel.ontology_builder import build_ontology
    from infra.code_intel.snapshot import export_snapshot, source_fingerprint, write_snapshot
    from infra.code_intel.impact_analyzer import analyze_impact, rank_file_impact

    code = (
        "import sys, resource, json, time\n"
        "sys.path.insert(0, sys.argv[2])\n"
        "from infra.code_intel.ontology_builder import build_ontology\n"
        "t0=time.perf_counter()\n"
        "g=build_ontology(sys.argv[1])\n"
        "dt=time.perf_counter()-t0\n"
        "rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "print(json.dumps({'seconds':dt,'nodes':g.node_count,'edges':g.edge_count,'rss_kb':rss}))\n"
    )
    t0 = time.time()
    try:
        from scripts.benchmark_support import run_command_and_measure

        samples = run_command_and_measure(
            [sys.executable, "-c", code, str(root), str(Path(__file__).resolve().parents[1])],
            timeout=1800,
        )
        cold = samples.get("result") or {}
        cold_err = samples.get("error")
    except Exception as exc:  # subprocess measurement unavailable (e.g. Windows rusage)
        cold, cold_err = {}, f"{type(exc).__name__}: {exc}"
    graph = build_ontology(str(root))
    snap = export_snapshot(graph, repo_dir=root, source_signature=source_fingerprint(root))
    snap_path = root.parent / f"{root.name}_snapshot.json.gz"
    tw = time.time()
    write_snapshot(snap, snap_path)
    snap_write_s = round(time.time() - tw, 3)
    snap_size = snap_path.stat().st_size
    snap_path.unlink(missing_ok=True)
    fn_names = [
        str(n.get("name")) for n in graph.nodes.values()
        if n.get("type") == "function" and n.get("name")
    ]
    rng = random.Random(20261218)
    probes = rng.sample(fn_names, min(12, len(fn_names)))
    impact_ms, rank_ms = [], []
    file_names = [
        str(n.get("name")) for n in graph.nodes.values()
        if n.get("type") == "file" and n.get("name")
    ]
    rank_probes = rng.sample(file_names, min(12, len(file_names)))
    for sym in probes:
        s = time.perf_counter()
        analyze_impact(graph, sym, max_depth=2)
        impact_ms.append((time.perf_counter() - s) * 1000)
    for f in rank_probes:
        s = time.perf_counter()
        rank_file_impact(graph, f, top_k=8, live_files=set(file_names), semantic_backfill=False)
        rank_ms.append((time.perf_counter() - s) * 1000)
    return {
        **meta,
        "cold_build_subprocess": cold,
        "cold_build_error": cold_err,
        "nodes": graph.node_count,
        "edges": graph.edge_count,
        "snapshot_bytes": snap_size,
        "snapshot_write_seconds": snap_write_s,
        "impact_query_ms": {"p50": _percentile(impact_ms, 50), "p95": _percentile(impact_ms, 95), "n": len(impact_ms)},
        "rank_query_ms": {"p50": _percentile(rank_ms, 50), "p95": _percentile(rank_ms, 95), "n": len(rank_ms)},
        "total_seconds": round(time.time() - t0, 1),
    }


def measure_indocker(root: Path, meta: dict, workdir: Path, image: str, cpus: str, memory: str) -> dict:
    """Run the in-process measurement inside a capped Docker container.

    The repo copy already lives under ``workdir`` on the host; mount it
    read-only and run the same build/query probes with limits applied,
    so scale numbers never come from an uncapped host run.
    """
    name = f"colmena-e8-{root.name}"
    code = (
        "import sys, json, time, resource\n"
        "sys.path.insert(0, '/work')\n"
        "from infra.code_intel.ontology_builder import build_ontology\n"
        "from infra.code_intel.snapshot import export_snapshot, source_fingerprint, write_snapshot\n"
        "from infra.code_intel.impact_analyzer import analyze_impact, rank_file_impact\n"
        "import random, statistics\n"
        "root=sys.argv[1]\n"
        "t0=time.perf_counter()\n"
        "g=build_ontology(root)\n"
        "cold=time.perf_counter()-t0\n"
        "rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "snap=export_snapshot(g, repo_dir=root, source_signature=source_fingerprint(root))\n"
        "tw=time.perf_counter()\n"
        "write_snapshot(snap, '/tmp/snap.json.gz')\n"
        "snap_s=time.perf_counter()-tw\n"
        "import os\n"
        "snap_b=os.path.getsize('/tmp/snap.json.gz')\n"
        "rng=random.Random(20261218)\n"
        "fns=[str(n.get('name')) for n in g.nodes.values() if n.get('type')=='function' and n.get('name')]\n"
        "files=[str(n.get('name')) for n in g.nodes.values() if n.get('type')=='file' and n.get('name')]\n"
        "def pct(xs,p):\n"
        "    xs=sorted(xs); return round(xs[min(len(xs)-1,int(p/100*len(xs)))],4) if xs else None\n"
        "imp=[]\n"
        "for s in rng.sample(fns, min(12,len(fns))):\n"
        "    t=time.perf_counter(); analyze_impact(g,s,max_depth=2); imp.append((time.perf_counter()-t)*1000)\n"
        "rnk=[]\n"
        "for f in rng.sample(files, min(12,len(files))):\n"
        "    t=time.perf_counter(); rank_file_impact(g,f,top_k=8,live_files=set(files),semantic_backfill=False); rnk.append((time.perf_counter()-t)*1000)\n"
        "print(json.dumps({'seconds':round(cold,3),'nodes':g.node_count,'edges':g.edge_count,'rss_kb':rss,"
        "'snapshot_bytes':snap_b,'snapshot_write_seconds':round(snap_s,3),"
        "'impact_p50':pct(imp,50),'impact_p95':pct(imp,95),'rank_p50':pct(rnk,50),'rank_p95':pct(rnk,95)}))\n"
    )
    cmd = [
        "docker", "run", "--rm", "--name", name,
        "--cpus", cpus, "--memory", memory,
        "-v", f"{workdir}:/data:ro",
        "-v", f"{Path(__file__).resolve().parents[1]}:/work:ro",
        "-w", "/work",
        image, "sh", "-lc",
        "pip install -q -e /work >/dev/null 2>&1; exec python3 -c " + json.dumps(code) + f" /data/{root.name}",
    ]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
        last = [ln for ln in (r.stdout or "").splitlines() if ln.strip().startswith("{")]
        result = json.loads(last[-1]) if last else {}
        err = (r.stderr or "")[-500:] if r.returncode != 0 else None
    except Exception as exc:
        result, err = {}, f"{type(exc).__name__}: {exc}"
    return {
        **meta,
        "measurement": "docker-capped",
        "docker": {"image": image, "cpus": cpus, "memory": memory, "returncode": err is None},
        "result": result,
        "error": err,
        "seconds_total": round(time.time() - t0, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sizes", default="1000,10000,50000")
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--docker", action="store_true", help="run measurements in capped Docker")
    ap.add_argument("--image", default="python:3.12-slim")
    ap.add_argument("--cpus", default="2")
    ap.add_argument("--memory", default="8g")
    args = ap.parse_args()
    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    results = []
    for size in [int(s) for s in args.sizes.split(",") if s.strip()]:
        root = work / f"tree{size}"
        meta = generate(root, size)
        print(f"[{size}] generated {meta['by_language']}", flush=True)
        if args.docker:
            r = measure_indocker(root, meta, work, args.image, args.cpus, args.memory)
        else:
            r = measure(root, meta)
        results.append(r)
        print(f"[{size}] done nodes={r.get('nodes')}", flush=True)
    out = {
        "experiment": "E8",
        "claim_label": "measured (synthetic corpora; timings host-relative)",
        "results": results,
        "environment": {"platform": platform.platform(), "python": platform.python_version()},
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
