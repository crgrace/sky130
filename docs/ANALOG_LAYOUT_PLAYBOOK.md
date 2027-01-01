# Analog Layout Playbook (SKY130 ↔ TSMC 180nm)

Living guide capturing all rules, patterns, signoff checklists, power-bus sizing equations, and tooling tips for AI-assisted programmatic analog layout in `crgrace/sky130`.

### Block-Specific Signoff Playbooks
- **[AFE, CSA & Amplifier Signoff Playbook](SIGNOFF_AFE_AMP.md)** — matching, dummies, summing-node shielding, guard rings, DNW trade-offs, and PEX checks.
- **[ADC, DAC, MDAC & Comparator Signoff Playbook](SIGNOFF_ADC_DAC.md)** — 3-domain partitioning, MIM cap arrays with perimeter dummies, comparator kickback/clock shielding, and reference routing.

---

## 1. 3-Tier Hierarchical Generator Architecture

Structure every macro generator into three abstraction tiers so agents optimize floorplanning, symmetry, and matching rather than low-level polygon spacing:

1. **Tier 1 — Deterministic PDK Primitives (`gdsfactory` / `klayout.db`)**
   - Snap **every** coordinate to the manufacturing grid (`GRID = 0.005 µm` on SKY130) to eliminate floating-point drift (`0.14 + 0.17 = 0.31000000000000005` → `*_OFFGRID` errors).
   - Use a single PDK rules/layer dictionary (`SKY130_RULES`, `SKY130_MIM_RULES`) so porting to TSMC 180nm swaps only the adapter dict.
   - Expose explicit side-margin `met2` ports (`x_src`, `x_gate`, `x_drn`) outside active diffusion so vertical trunks never cross internal device jumpers.
2. **Tier 2 — Matched Block Assemblers**
   - **Differential Pairs:** Symmetric ABBA / BAAB split centered on `x = 0` with identical finger widths $W_f$ and lengths $L$; add outer dummy fingers tied strictly to the quiet bulk rail:
     - **NMOS Dummies → `VSSA` (or Ground):** Tying dummy gate, source, and drain to `VSSA` keeps the device firmly in accumulation/cut-off ($V_{GS} = 0\text{ V}$).
     - **PMOS Dummies → `VDDA` (N-well potential):** Tying dummy gate, source, drain, and bulk to `VDDA` keeps $V_{GS} = 0\text{ V}$, ensuring the device stays completely off and avoids gate-to-bulk stress.
   - **Current Mirrors & Loads:** Interdigitate reference and mirror devices (`R-M-M-R`) with identical $W_f, L$.
   - **Guard Rings (`add_tap_ring`):** Wrap NMOS blocks in a full 4-sided `PTAP` ring (`VSSA`) and PMOS blocks in a full 4-sided `NTAP` ring (`VDDA3P3`) inside the unified `nwell` to isolate substrate noise and satisfy `nwell.4`.
3. **Tier 3 — Symmetric Floorplan & Track Router**
   - Anchor every differential block on a **vertical symmetry axis `x = 0`**.
   - Place matching cascodes and loads directly above their paired transistors (e.g., `M5` above `M3` at `-x`, `M6` above `M4` at `+x`) so `OUTN` and `OUTP` run straight up/down as mirrored pairs with minimal $\Delta C$.
   - Keep **multi-channel Y-pitch ≤ 65 µm** so 16 GigaSphere channels abut cleanly vertically with shared `VDDA3P3` / `VSSA` rails.

---

## 2. SKY130A Analog-Safe Layer Map (GDS `(layer, datatype)`)

| Layer | GDS | Notes |
|---|---|---|
| `nwell` | `(64, 20)` | Unified well enclosing all PMOS + `NTAP` guard ring |
| `diff` / `tap` | `(65, 20)` / `(65, 44)` | Active diffusion / substrate & well tap |
| `poly` | `(66, 20)` | Gate polysilicon |
| `licon1` | `(66, 44)` | Contact (0.17 × 0.17 µm) |
| `li1` / `mcon` | `(67, 20)` / `(67, 44)` | Local interconnect (**high $R_\square \approx 12.8\ \Omega/\square$**) / contact to `met1` |
| `met1` / `via1` | `(68, 20)` / `(68, 44)` | Horizontal device buses (`R_sq ~ 0.125 Ω/□`) |
| `met2` / `via2` | `(69, 20)` / `(69, 44)` | Vertical side-margin routing trunks |
| `met3` / `via3` | `(70, 20)` / `(70, 44)` | Horizontal routing channels & power rails (`R_sq ~ 0.047 Ω/□` @ 25°C) |
| `met4` / `capm` | `(71, 20)` / `(89, 44)` | MIM cap (`cap_mim_m3_1`, `~2.0 fF/µm²`) top plate & dielectric |
| `hvi` | `(75, 20)` | 3.3 V / 5 V thick-oxide marker (`g5v0d10v5`) |
| `nsdm` / `psdm` | `(93, 44)` / `(94, 20)` | N+ / P+ implant (merge adjacent boxes to avoid hole/spacing errors) |
| `npc` | `(95, 20)` | Continuous nitride poly cut over gate contact bars (`npc.2`) |
| `met3.pin` / `label` | `(70, 16)` / `(70, 5)` | **Place `.pin` rectangle + `.label` text** for both KLayout & Magic/Netgen LVS |

---

## 3. Routing, Matching & Mixed-Signal Hints

- **Never use `li1` for long signal routes:** Drop `mcon` immediately on top of `licon1` and route in `met1`/`met2`/`met3`.
- **Dedicated M3 Routing Channels:** Leave generous horizontal channels (`1.2–1.3 µm` track pitch for `0.50 µm` `met3`) between NMOS and PMOS guard rings and above/below the strips so zero wires cross active diffusion.
- **MIM over MOM for Stage-1 Caps:** Use `cap_mim_m3_1` (`met3`–`capm`–`met4`, ~2 fF/µm²) with `4 × 10` common-centroid checkerboards (exact `19:20 = 0.950` ratio for `380 fF / 400 fF`) to fit both differential sides inside `Y ≤ 41 µm`.
- **Comparator Clock Shielding:** Route `CLK` / `CLKB` on `met3` or shield them with a grounded `VSSA` `met1`/`met2` trace between clocks and `INP`/`INN` to prevent kickback noise.
- **Prefer Side-Margin `met2` Ports:** Keeping internal M2 jumpers inside active diffusion isolated from side-margin M2 trunks eliminates `m2.2` spacing violations.
- **Anti-Short Rule for Inter-Block `via3` & M3/M4 Jumpers:**
  1. **Never drop `via3` blind at a text label** — confirm the target M3 polygon under the pad is the exact single intended net.
  2. **Never route an M3 jumper across a sub-block M3 rail** (e.g., `VDDA3P3`/`VSSA` or internal M3 signal buses). Cross blocks on an unused upper layer (e.g., `M4` over `M1–M3`-only analog blocks) and place M3 jumpers **strictly inside open routing corridors** between the blocks and power rails.
  3. **Bridge every crossing on the orthogonal layer:** any vertical `M4` riser crossing a horizontal `M4` bus must terminate before the crossed track, drop through `via3 → short vertical M3 bridge → via3`, and resume on `M4`.
  4. **Mandatory automated gate:** run `python scripts/check_gds_shorts.py <layout.gds>` (`< 1 s` M3/via3/M4 union-find check) alongside KLayout DRC **before** launching Magic PEX.

---

## 4. Power & Ground Bus Sizing (IR Drop + Electromigration)

Use worst-case commercial temperature **`85 °C`** (cryogenic `77 K` lowers metal resistance dramatically, so sizing for `85 °C` covers both modes).

### Formulas
- **Electromigration (EM) minimum width:**
  $$W_{\text{EM}} \ge \frac{I_{\text{DC}}}{J_{\max}}$$
  Conservative SKY130 `met3` design limit @ `85 °C`: $J_{\max} = 0.5\text{ mA}/\mu\text{m}$ (typical foundry limit $\approx 1.0\text{ mA}/\mu\text{m}$).
  Conservative `via2` EM limit @ `85 °C`: $I_{\text{via,max}} \approx 0.15\text{ mA/via}$ (always use redundant multi-via arrays on supply drops!).
- **IR Drop minimum width** (rail length $L$, sheet resistance $R_\square \approx 0.058\ \Omega/\square$ for `met3` at `85 °C`, double-end-fed effective resistance $R_{\text{eff}} = \frac{1}{4} R_\square L / W$):
  $$W_{\text{IR}} \ge \frac{I \cdot R_\square \cdot L_{\text{eff}}}{\Delta V_{\max}}$$

### GigaSphere Tier-A OTA Strip Verification (`VDDA3P3` / `VSSA` on `met3`)
- **Current budget:** $I_{\text{DC}} = 0.65\text{ mA}$ (`2.14 mW` @ `3.3 V`), strip span $L = 261.7\ \mu\text{m}$ (double-end-fed $L_{\text{eff}} = 65.4\ \mu\text{m}$).
- **Selected rail width:** **`W = 3.00 µm` `met3`** with **`1 × 3` redundant `via2` arrays** at every drop:
  - **EM current density:** $J = 0.65 / 3.00 = 0.217\text{ mA}/\mu\text{m}$ (**`2.3×` margin** vs. conservative `0.5 mA/µm`, **`4.6×`** vs. `1.0 mA/µm`).
  - **DC IR drop (double-end-fed):** $\Delta V_{\text{DC}} = 0.65\text{ mA} \times 0.058 \times 65.4 / 3.00 = \mathbf{0.82\text{ mV}}$ (**`0.025%` of `3.3 V`**).
  - **Via EM capacity:** `4` drops on `VDDA3P3` × `3` `via2` = `12` vias (`1.8 mA` safe DC → **`2.8×` margin**); `3` drops on `VSSA` × `3` `via2` = `9` vias (`1.35 mA` safe DC → **`2.1×` margin**).
- **Top-Level 16-Channel Array Rule:** Local `3.0 µm` `met3` rails carry **only single-channel current**. At full-chip assembly (`~10.4 mA` DC Tier-A alone, `~30 mA` total ADC), stitch the left and right edges of all 16 channels with wide (`15–30 µm`) vertical **`met4`/`met5` power trunks** in a star/mesh grid.

---

## 5. Closed-Loop Verification & KLayout Quick Commands

```bash
# Activate environment + load `kls` alias (auto-loads sky130A.lyp)
source /Users/tito/Projects/sky130/env.sh

# Open GDS with SKY130 colors & names (press '*' inside KLayout for full hierarchy!)
kls scratch/gigasphere_tierA_telescopic_ota_strip_sky130.gds

# Automated KLayout DRC (FEOL + BEOL + OFFGRID) with exact (x, y) violation coords
python scripts/run_klayout_drc.py scratch/gigasphere_tierA_telescopic_ota_strip_sky130.gds

# Automated KLayout LVS
python scripts/run_klayout_lvs.py \
  scratch/gigasphere_tierA_telescopic_ota_strip_sky130.gds \
  circuits/gigasphere_tierA_telescopic_ota_strip.spice
```

### Magic / Netgen LVS & PEX (inside `iic-osic-tools` Docker)
```tcl
# extract.tcl
gds read ota.gds
load ota_top
extract all
ext2spice lvs
ext2spice -o ota_extracted.spice
quit -noprompt
```
```bash
netgen -batch lvs "ota_extracted.spice ota_top" "ota_schematic.spice ota_top" sky130A_setup.tcl lvs_report.out
```
