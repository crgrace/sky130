# Signoff Playbook — ADC, DAC, MDAC & Comparator Blocks

Part of the [Analog Layout Playbook](ANALOG_LAYOUT_PLAYBOOK.md). Use this checklist before promoting any pipelined ADC stage, CDAC/MIM array, sampling switch bank, or dynamic comparator macro to full-chip assembly.

---

## 1. Three-Domain Floorplan Partitioning
- [ ] Physical X-separation maintained between **Quiet Analog** (OTA, MIM cap array, reference buffers), **Mixed-Signal Switching** (bootstrapped switches, TGATEs), and **Digital Control** (comparators, 3.3 V clock gen, level shifters).
- [ ] Multi-channel **Y-pitch ≤ 65 µm** preserved for vertical 16-channel abutment with shared `VDDA3P3` / `VSSA` rails.
- [ ] Dedicated `AVDD`/`VSSA` analog rails isolated from `DVDD`/`VSSD` digital/clock switching rails.

## 2. Capacitor / Resistor Array Symmetry
- [ ] Identical unit cells arranged in a common-centroid checkerboard (e.g., `4 × 10` `cap_mim_m3_1` for GigaSphere Stage-1 `C_S = 380 fF` / `C_F = 400 fF`, exact `19:20 = 0.950` ratio).
- [ ] **Perimeter dummy unit capacitors** surround the outer boundary so edge fringing capacitance is uniform across every active bit/unit.
- [ ] Routing over the capacitor array is completely symmetric; **no clocks or digital buses cross over the cap array**.
- [ ] Bottom-plate routing isolated from sensitive top-plate virtual-ground nodes (`V_SUM`).

## 3. Comparator Kickback & Offset Control
- [ ] Pre-amp and regenerative latch transistors mirrored symmetrically left/right around a central axis.
- [ ] Dedicated guard ring surrounds each comparator to prevent high-speed regeneration kickback from coupling into references or the sampling network.
- [ ] Clock lines (`CLK`, `CLKB`) routed on `met3` or laterally shielded with quiet `VSSA` traces between clocks and `INP`/`INN`.

## 4. Reference, Clock & Post-Layout (PEX) Signoff
- [ ] `VREFP` / `VREFN` routed as wide, low-impedance differential pairs flanked by `VSSA` shields.
- [ ] Sampling clocks routed differentially or coaxially shielded to minimize aperture jitter.
- [ ] KLayout DRC (`sky130A_mr.drc`, FEOL + BEOL + OFFGRID): **0 violations**.
- [ ] KLayout LVS (`sky130.lvs`) and/or Netgen LVS: **Netlists match**.
- [ ] Magic PEX (`R+C+CC`) + `ngspice` check: verify dynamic settling + Legendre calibration residual (`< 0.5–1.0 LSB_14`), comparator regeneration delay & kickback, and bootstrapped switch $R_{\text{on}}$ flatness across full swing.
