"""Circular dependency detector — standalone script."""
import os
from pathlib import Path
import sys

def find_circular_imports(root_dir):
    """Find circular import chains using DFS."""
    def _is_link(path):
        try:
            return os.path.islink(path) or Path(path).is_junction()
        except (OSError, RuntimeError):
            return os.path.islink(path)

    # Build import graph
    graph = {}
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [
            d for d in dirnames
            if d not in {'.venv', '__pycache__', '.git', 'node_modules'}
            and not _is_link(os.path.join(dirpath, d))
        ]
        for f in filenames:
            if f.endswith('.py'):
                path = os.path.join(dirpath, f)
                if _is_link(path):
                    continue
                rel = os.path.relpath(path, root_dir).replace('\\', '/')
                mod = rel.replace('.py', '').replace('/', '.')
                if mod.endswith('.__init__'):
                    mod = mod[:-9]
                imports = set()
                try:
                    with open(path, 'r', encoding='utf-8', errors='replace') as fh:
                        for line in fh:
                            line = line.strip()
                            if line.startswith('import '):
                                parts = line.split()
                                for p in parts[1:]:
                                    p = p.split('#')[0].strip()
                                    if p.startswith(('app', 'core', 'infra', 'config', 'modules')):
                                        imports.add(p.split('.')[0])
                            elif line.startswith('from '):
                                parts = line.split()
                                if len(parts) > 1:
                                    p = parts[1]
                                    if p.startswith(('app', 'core', 'infra', 'config', 'modules')):
                                        imports.add(p.split('.')[0])
                except Exception:
                    pass
                if imports:
                    graph[mod] = imports

    # DFS cycle detection
    cycles = []
    visited = set()
    path = []
    path_set = set()

    def dfs(node):
        if node in path_set:
            idx = path.index(node)
            cycle = path[idx:] + [node]
            cycles.append(cycle)
            return
        if node in visited or node not in graph:
            return
        visited.add(node)
        path.append(node)
        path_set.add(node)
        for dep in graph.get(node, set()):
            if dep != node:
                dfs(dep)
        path.pop()
        path_set.discard(node)

    for node in list(graph.keys()):
        dfs(node)

    return cycles


if __name__ == '__main__':
    for project in [sys.argv[1]] if len(sys.argv) > 1 else ['.']:
        print(f"\nScanning {project}...")
        cycles = find_circular_imports(project)
        if cycles:
            print(f"  {len(cycles)} circular chains found:")
            for c in cycles[:10]:
                print(f"    {' → '.join(c)}")
        else:
            print("  No circular dependencies found")
