"""UV-space density masks for particle-density driven fur (pure Python, no bpy/numpy).

A triangle record is ``(uv0, uv1, uv2, w0, w1, w2, area, v0, v1, v2)`` with absolute UVs
(UDIM tiles allowed), density weights 0..1, 3-D area and mesh vertex indices.

The mask is the transport between Blender's density vertex group and the Unity mesh:
Unity classifies every triangle by sampling the mask at the triangle's UV centroid.
``build_masks`` therefore replays exactly that rule on the source triangles and reports
how much area would be classified differently from the vertex group (mismatch).
"""

from __future__ import annotations

import math


def weight_byte(weight):
    return max(0, min(255, int(weight * 255.0 + 0.5)))


def tile_of(tri):
    return (int(math.floor((tri[0][0] + tri[1][0] + tri[2][0]) / 3.0)),
            int(math.floor((tri[0][1] + tri[1][1] + tri[2][1]) / 3.0)))


def udim_number(tile):
    return 1001 + tile[0] + 10 * tile[1] if 0 <= tile[0] < 10 and tile[1] >= 0 else 0


def is_fur(tri, threshold_byte):
    return weight_byte((tri[3] + tri[4] + tri[5]) / 3.0) >= threshold_byte


def fur_tiles(triangles):
    """Tiles that contain at least one triangle with a non-zero density weight."""
    return sorted({tile_of(t) for t in triangles if max(t[3], t[4], t[5]) > 0.0})


class DensityMask:
    """Square 8-bit mask; row 0 is v = 0 (bottom), like Unity's GetPixels32."""

    def __init__(self, size):
        self.size = size
        self.value = bytearray(size * size)
        self.occupied = bytearray(size * size)
        self._stamps = []

    def add_triangle(self, a, b, c, wa, wb, wc):
        """Rasterise one triangle (tile-local UVs) with interpolated weights, max-combined."""
        n = self.size
        ax, ay, bx, by, cx, cy = a[0] * n, a[1] * n, b[0] * n, b[1] * n, c[0] * n, c[1] * n
        area2 = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
        hit = False
        if abs(area2) > 1e-12:
            inv = 1.0 / area2
            x0 = max(0, int(math.floor(min(ax, bx, cx))))
            x1 = min(n - 1, int(math.floor(max(ax, bx, cx))))
            y0 = max(0, int(math.floor(min(ay, by, cy))))
            y1 = min(n - 1, int(math.floor(max(ay, by, cy))))
            value, occupied = self.value, self.occupied
            for y in range(y0, y1 + 1):
                py = y + 0.5
                row = y * n
                for x in range(x0, x1 + 1):
                    px = x + 0.5
                    l0 = ((bx - px) * (cy - py) - (cx - px) * (by - py)) * inv
                    if l0 < -1e-9:
                        continue
                    l1 = ((cx - px) * (ay - py) - (ax - px) * (cy - py)) * inv
                    if l1 < -1e-9:
                        continue
                    l2 = 1.0 - l0 - l1
                    if l2 < -1e-9:
                        continue
                    hit = True
                    occupied[row + x] = 1
                    v = weight_byte(l0 * wa + l1 * wb + l2 * wc)
                    if v > value[row + x]:
                        value[row + x] = v
        if not hit:  # smaller than a texel: decided after all centre-covering triangles are in
            self._stamps.append(((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, weight_byte((wa + wb + wc) / 3.0)))

    def index(self, u, v):
        n = self.size
        return min(n - 1, max(0, int(v * n))) * n + min(n - 1, max(0, int(u * n)))

    def finalize(self, padding=0):
        """Resolve sub-texel triangles, then grow fur values into texels no triangle covers
        (UV gutters only), so bilinear/mip sampling at island borders stays inside the fur."""
        fresh = {}
        for u, v, value in self._stamps:
            i = self.index(u, v)
            if not self.occupied[i]:
                fresh[i] = max(fresh.get(i, 0), value)
        for i, value in fresh.items():
            self.occupied[i] = 1
            self.value[i] = value
        self._stamps = []
        n = self.size
        frontier = [i for i in range(n * n) if self.value[i]] if padding > 0 else []
        for _ in range(padding):
            grown = []
            for i in frontier:
                v, x = self.value[i], i % n
                for j in (i - n, i + n, i - 1 if x > 0 else -1, i + 1 if x < n - 1 else -1):
                    if 0 <= j < n * n and not self.occupied[j] and self.value[j] < v:
                        self.value[j] = v
                        grown.append(j)
            frontier = grown

    def sample_byte(self, u, v):
        return self.value[self.index(u, v)]

    def rows_top_down(self):
        n = self.size
        return b"".join(bytes(self.value[y * n:(y + 1) * n]) for y in range(n - 1, -1, -1))


def _islands(triangles, flags):
    """Connected components (shared mesh vertices) of fur triangles, largest first."""
    parent = {}

    def find(x):
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    for tri, fur in zip(triangles, flags):
        if fur:
            for v in tri[7:10]:
                parent.setdefault(v, v)
            r0, r1, r2 = find(tri[7]), find(tri[8]), find(tri[9])
            parent[r1] = r0
            parent[r2] = r0
    groups = {}
    for tri, fur in zip(triangles, flags):
        if not fur:
            continue
        g = groups.setdefault(find(tri[7]), {"triangles": 0, "area": 0.0, "u_min": 1e9, "v_min": 1e9, "u_max": -1e9, "v_max": -1e9, "tile": tile_of(tri)})
        g["triangles"] += 1
        g["area"] += tri[6]
        for uv in tri[0:3]:
            g["u_min"], g["u_max"] = min(g["u_min"], uv[0]), max(g["u_max"], uv[0])
            g["v_min"], g["v_max"] = min(g["v_min"], uv[1]), max(g["v_max"], uv[1])
    ordered = sorted(groups.values(), key=lambda g: (-g["area"], g["u_min"], g["v_min"]))
    for g in ordered:
        g["udim"] = udim_number(g.pop("tile"))
    return ordered


def build_masks(triangles, size, threshold_byte, padding=0):
    """Rasterise the density group of one material slot.

    Returns dict(masks={(tile_u, tile_v): DensityMask}, stats={...}, islands=[...]).
    """
    masks = {tile: DensityMask(size) for tile in fur_tiles(triangles)}
    tiles = [tile_of(t) for t in triangles]
    for tri, tile in zip(triangles, tiles):
        mask = masks.get(tile)
        if mask is not None:
            ou, ov = tile
            mask.add_triangle((tri[0][0] - ou, tri[0][1] - ov), (tri[1][0] - ou, tri[1][1] - ov),
                              (tri[2][0] - ou, tri[2][1] - ov), tri[3], tri[4], tri[5])
    for mask in masks.values():
        mask.finalize(padding)

    flags = [is_fur(t, threshold_byte) for t in triangles]
    total = fur_area = false_fur = missed = 0.0
    fur_count = 0
    for tri, tile, fur in zip(triangles, tiles, flags):
        area = tri[6]
        total += area
        mask = masks.get(tile)
        predicted = False
        if mask is not None:
            cu = (tri[0][0] + tri[1][0] + tri[2][0]) / 3.0 - tile[0]
            cv = (tri[0][1] + tri[1][1] + tri[2][1]) / 3.0 - tile[1]
            predicted = mask.sample_byte(cu, cv) >= threshold_byte
        if fur:
            fur_count += 1
            fur_area += area
            if not predicted:
                missed += area
        elif predicted:
            false_fur += area
    stats = {"triangles": len(triangles), "fur_triangles": fur_count, "total_area": total, "fur_area": fur_area,
             "coverage_ratio": fur_area / total if total > 0 else 0.0,
             "false_fur_ratio": false_fur / fur_area if fur_area > 0 else 0.0,
             "missed_fur_ratio": missed / fur_area if fur_area > 0 else 0.0}
    stats["mismatch_ratio"] = stats["false_fur_ratio"] + stats["missed_fur_ratio"]
    return {"masks": masks, "stats": stats, "islands": _islands(triangles, flags)}
