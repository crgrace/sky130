# Signoff Playbook — AFE, CSA & Amplifier Blocks

Part of the [Analog Layout Playbook](ANALOG_LAYOUT_PLAYBOOK.md). Use this checklist before promoting any AFE, Charge-Sensitive Amplifier (CSA), OTA, or reference buffer macro to full-chip assembly.

---

## 1. Matching & Offset Signoff
- [ ] Input differential pairs and current-mirror loads use symmetric common-centroid / mirror placement centered on `x = 0` (`A-B-B-A` or `M9`-centered mirror).
- [ ] Uniform finger orientation, finger width ($W_f$), channel length ($L$), and poly pitch across every matched device.
- [ ] **Perimeter dummy fingers** (≥ 1–2 fingers per outer edge) flank every matched transistor array for uniform STI stress and poly-etch loading:
  - **NMOS Dummies → `VSSA`:** Gate/source/drain tied to `VSSA` ($V_{GS} = 0\text{ V}$, cut-off/accumulation).
  - **PMOS Dummies → `VDDA`:** Gate/source/drain/bulk tied to `VDDA` ($V_{GS} = 0\text{ V}$, off, zero gate-to-bulk stress).
- [ ] Active fingers sit well back from `nwell` edges to minimize Well Proximity Effect (WPE) $V_{th}$ shifts.

## 2. Noise & Substrate Isolation Signoff
- [ ] High-impedance summing nodes and virtual-ground inputs (`INP`, `INN`, CSA input `QIN`) are kept as short as possible and laterally shielded with quiet `VSSA`.
- [ ] No digital or clock metal runs underneath or overhead of summing nodes unless shielded by a quiet reference plane.
- [ ] Full 4-sided `PTAP` (`VSSA`) and `NTAP` (`VDDA3P3`) guard rings enclose NMOS and PMOS blocks separately.
- [ ] Deep N-Well (`DNW`) isolation evaluated at the **channel/AFE boundary** (avoid per-subblock DNW inside `Y ≤ 65 µm` strips where `dnwell.2` eats vertical pitch).

## 3. Routing, EM/IR & Parasitics Signoff
- [ ] Differential signal paths (`INP`/`INN`, `OUTP`/`OUTN`) have matched length, width, via counts, and layer transitions (`met1` → `met2` → `met3`).
- [ ] Supply/ground rails sized for `85 °C` EM (`J <= 0.5 mA/µm` conservative) and IR drop (`< 1 mV` DC on quiet analog rails) with redundant multi-via arrays (`≥ 3×` vias per drop).
- [ ] Zero long signal routes on `li1`.
- [ ] Explicit `met*.pin` rectangles + `.label` text placed for KLayout and Magic/Netgen LVS.

## 4. Physical & Post-Layout (PEX) Signoff
- [ ] KLayout DRC (`sky130A_mr.drc`, FEOL + BEOL + OFFGRID): **0 violations**.
- [ ] KLayout LVS (`sky130.lvs`) and/or Netgen LVS: **Netlists match**.
- [ ] Magic PEX (`R+C+CC`) + `ngspice` check: extracted DC gain $A_0$, GBW, closed-loop phase margin $\text{PM}_{\text{cl}}$, input-referred noise, and offset verified across PVT (`tt/27°C`, `ss/85°C`, `ff/-40°C`).
