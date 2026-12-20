"""并查集（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from collections import defaultdict


# ── Union-Find ────────────────────────────────────


class _UnionFind:
    """Simple Union-Find to merge alias groups."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}
        self._size: dict[str, int] = {}  # root -> group size

    def find(self, x: str) -> str:
        if x not in self.parent:
            self.parent[x] = x
            self._size[x] = 1
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # Union by size — attach smaller to larger
            if self._size.get(ra, 1) < self._size.get(rb, 1):
                self.parent[ra] = rb
                self._size[rb] = self._size.get(rb, 1) + self._size.get(ra, 1)
            else:
                self.parent[rb] = ra
                self._size[ra] = self._size.get(ra, 1) + self._size.get(rb, 1)

    def group_size(self, x: str) -> int:
        """Return the size of the group containing x."""
        if x not in self.parent:
            return 0
        return self._size.get(self.find(x), 1)

    def groups(self) -> dict[str, list[str]]:
        """Return root -> list of members."""
        result: dict[str, list[str]] = defaultdict(list)
        for x in self.parent:
            result[self.find(x)].append(x)
        return result


