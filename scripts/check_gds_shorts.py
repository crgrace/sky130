#!/usr/bin/env python3
"""Fast (<1 s) M3/via3/M4 union-find connectivity checker for GDS layouts.

Flags any two distinct net labels that are electrically shorted together
through M3, via3, and M4 polygons (ignoring explicit alias pairs such as
`VDDA3P3` / `VDDA3P3_CH` and `VSSA` / `VSSA_CH`).
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import klayout.db as kdb

DEFAULT_ALIAS_GROUPS = [
    {"VDDA3P3", "VDDA3P3_CH"},
    {"VSSA", "VSSA_CH", "VSSA_N", "VSSA_P"},
]


def _canonical(label: str, alias_groups: list[set[str]]) -> str:
    for g in alias_groups:
        if label in g:
            return sorted(g)[0]
    return label


def check_m3_m4_shorts(gds_path: Path, alias_groups: list[set[str]] | None = None) -> list[list[str]]:
    aliases = DEFAULT_ALIAS_GROUPS if alias_groups is None else alias_groups
    ly = kdb.Layout()
    ly.read(str(gds_path))
    top = ly.top_cell()
    top.flatten(-1, True)

    l_m3 = ly.find_layer(70, 20)
    l_v3 = ly.find_layer(70, 44)
    l_m4 = ly.find_layer(71, 20)
    l_capm = ly.find_layer(89, 44)
    l_m3l = ly.find_layer(70, 5)
    l_m4l = ly.find_layer(71, 5)

    if l_m3 is None and l_m4 is None:
        return []

    r_m3 = list(kdb.Region(top.begin_shapes_rec(l_m3)).merged().each()) if l_m3 is not None else []
    reg_v3 = kdb.Region(top.begin_shapes_rec(l_v3)).merged() if l_v3 is not None else kdb.Region()
    if l_capm is not None:
        # In SKY130 `cap_mim_m3_1`, `via3` over `capm (89, 44)` contacts `capm` to `M4`, NOT `M3`!
        reg_v3 = reg_v3 - kdb.Region(top.begin_shapes_rec(l_capm)).merged()
    r_v3 = list(reg_v3.each())
    r_m4 = list(kdb.Region(top.begin_shapes_rec(l_m4)).merged().each()) if l_m4 is not None else []

    parent = list(range(len(r_m3) + len(r_m4)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    m3_reg = [kdb.Region(p) for p in r_m3]
    m4_reg = [kdb.Region(p) for p in r_m4]

    for v in r_v3:
        vb = v.bbox()
        vr = kdb.Region(v)
        h3 = [i for i, p in enumerate(r_m3) if p.bbox().overlaps(vb) and not (m3_reg[i] & vr).is_empty()]
        h4 = [len(r_m3) + j for j, p in enumerate(r_m4) if p.bbox().overlaps(vb) and not (m4_reg[j] & vr).is_empty()]
        all_h = h3 + h4
        for k in all_h[1:]:
            union(all_h[0], k)

    nets: dict[int, set[str]] = {}
    for li, base, regs in [(l_m3l, 0, r_m3), (l_m4l, len(r_m3), r_m4)]:
        if li is None:
            continue
        it = top.begin_shapes_rec(li)
        while not it.at_end():
            s = it.shape()
            if s.is_text():
                pt = s.text.position()
                for idx, p in enumerate(regs):
                    if p.bbox().contains(pt) and p.inside(pt):
                        nets.setdefault(find(base + idx), set()).add(s.text.string)
                        break
            it.next()

    shorts: list[list[str]] = []
    for lbls in nets.values():
        canon = {_canonical(x, aliases) for x in lbls}
        if len(canon) > 1:
            shorts.append(sorted(lbls))
    return sorted(shorts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("gds", type=Path)
    args = ap.parse_args()
    shorts = check_m3_m4_shorts(args.gds)
    if shorts:
        print(f"[FAIL] {len(shorts)} M3/via3/M4 net short(s) in {args.gds}:")
        for s in shorts:
            print(f"  SHORT: {s}")
        return 1
    print(f"[PASS] 0 unintended M3/via3/M4 net shorts in {args.gds}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
