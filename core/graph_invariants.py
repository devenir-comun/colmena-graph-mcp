from __future__ import annotations
from dataclasses import dataclass, field


@dataclass(frozen=True)
class GraphInvariants:
    topology: str

    pagerank: dict[str, float] = field(default_factory=dict)
    community_labels: dict[str, int] = field(default_factory=dict)
    modularity: float = 0.0
    degree_centrality: dict[str, float] = field(default_factory=dict)
    eigenvector_centrality: dict[str, float] = field(default_factory=dict)
    betweenness_centrality: dict[str, float] | None = None
    top_systemic_nodes: list[tuple[str, float]] = field(default_factory=list)
    bridge_decisions: list[str] = field(default_factory=list)

    n_communities: int = field(default=0)
    total_nodes: int = 0
    total_edges: int = 0
    graph_density: float = 0.0
    avg_clustering_coeff: float = 0.0
    mean_path_length: float = 0.0

    computed_at: float = 0.0
    compute_ms: float = 0.0

    @property
    def hub_spoke_score(self) -> float:
        """Ratio of top-10% node degree to total — higher means more hub-like."""
        if not self.degree_centrality or self.total_nodes < 3:
            return 0.0
        sorted_degrees = sorted(self.degree_centrality.values(), reverse=True)
        top_k = max(1, self.total_nodes // 10)
        top_degree_sum = sum(sorted_degrees[:top_k])
        total_degree = sum(sorted_degrees)
        if total_degree <= 0:
            return 0.0
        return top_degree_sum / total_degree

    @property
    def is_oligopolistic(self) -> bool:
        """True when top-3 PageRank nodes hold >50% of total rank mass."""
        if not self.pagerank or len(self.pagerank) < 3:
            return False
        top3 = sorted(self.pagerank.values(), reverse=True)[:3]
        total = sum(self.pagerank.values())
        if total <= 0:
            return False
        return sum(top3) / total > 0.5

    @property
    def is_fragmented(self) -> bool:
        """True when high modularity splits a small graph into many communities."""
        return bool(self.modularity > 0.6 and self.n_communities > 10 and self.total_nodes < 100)

    @property
    def pagerank_concentration(self) -> float:
        """Fraction of total PageRank held by the top-3 nodes (0-1)."""
        if not self.pagerank or len(self.pagerank) < 3:
            return 0.0
        top3 = sorted(self.pagerank.values(), reverse=True)[:3]
        total = sum(self.pagerank.values())
        if total <= 0:
            return 0.0
        return sum(top3) / total

    @property
    def empty(self) -> bool:
        """True when the graph has no nodes or no edges."""
        return self.total_nodes == 0 or self.total_edges == 0
