# GigaSphere SKY130 — Power Architecture, SPI Dynamic-Bias Control & Per-Channel Powerdown Specification

> **Status:** All new cells (`gigasphere_dyn_bias_ctrl_sky130`, `gigasphere_ch_pdn_bias_mux_sky130`, `gigasphere_tierA_telescopic_ota_dyn_sky130`, `gigasphere_vref18_buf_sky130`) are **0 KLayout `sky130A_mr.drc` violations**, **strict Magic + Netgen LVS PASS (`Circuits match uniquely!`)**, and verified on **Magic C+CC post-layout PEX (`cthresh 0`)** in `ngspice`.

---

## 1. Dual-Domain `K = 3` 18-Stage MoA Architecture Summary

| Section | Stages | Supply | Device / Oxide | MIM Caps (`C_S : C_F`) | Nominal Gain | Area / Notes |
|---|---|---|---|---|---|---|
| **Tier A (Front-End)** | `S1` | `3.3 V` (`VDDA3P3`) | `5V` thick-oxide (`g5v0d10v5`, `L=0.55×`) | `19:20` (`388 / 408 fF`) | `~1.94 V/V` | Symmetrically-gated dynamic-bias OTA (`20/45/35%` legs) |
| **Tier B (Mid-End)** | `S2` | `3.3 V` (`VDDA3P3`) | `5V` thick-oxide (`g5v0d10v5`, `L=0.55×`) | `20:20` (`204 / 204 fF`) | `~1.85 V/V` | `C_S = C_F` (finite OTA gain keeps `G < 2`, overrange-safe) |
| **Tier B (`1×` Handoff)** | `S3` | `3.3 V` (`VDDA3P3`) | `5V` thick-oxide (`g5v0d10v5`, `L=0.55×`) | `10:10` (`102 / 102 fF`) | `~0.85 V/V` | Non-flip-around (`M_INF → VCM`) attenuates `2.0 Vppd → 0.9 Vppd` for `1.8 V` back-end |
| **Tier C (Back-End)** | `S4–S17` (`14×`) | `1.8 V` (`VDD18`) | **`1.8 V` LVT (`01v8_lvt`, `LVTN (125,44)`)** | **`9:8` (`92 / 82 fF`, `G_ideal = 2.125`)** | `1.94–1.98 V/V` (`27°C`) | Cryo-proof down to `−200°C` (`73 K`); `377.62 × 194.32 µm` (`0` DRC, LVS PASS) |
| **Flash Back-End** | `S18` | `1.8 V` (`VDD18`) | `1.8 V` Double-Tail + series PMOS header | — | 2-bit | Crowbar-free reset (`0.12 nA` static leakage) |
| **Internal `1.8 V` Ref Buf** | 1 / ch (or shared) | `3.3 V → 1.8 V` | `3×` Unity-Gain Miller Op-Amps (`LVTN`) | `510 fF` comp MIM | `1.35 / 0.45 / 0.90 V` | `< 1 mV` DC error (`+27°C` to `−200°C`); `0.46–0.51 mW` active; **`0.003 nA` Hi-Z defeat** |
| **Full 18-Stage Channel** | `S1–S18` | `3.3 V` + `1.8 V` | Dual-domain MoA | — | `12.0 b` Phase-B ENOB | **`4147.89 × 639.42 µm` (`2.652 mm²`)**, `8.0–9.8 mW` active, **`0.230 µW` in `PDN_CH = 1`** |

### Cryogenic (`−200°C` / `73 K`) Design Rules Enforced
1. **All `1.8 V` back-end blocks (`OTA`, `SW`, `CMFB`, `vref18_buf`, `ch_pdn_bias_mux` 1.8 V bank)** include `LVTN (125, 44)` (`nfet_01v8_lvt` / `pfet_01v8_lvt`) so `V_th,n + |V_th,p|` stays well below `1.8 V` at `73 K` (eliminating the mid-rail TGATE dead zone).
2. **All analog bias/reference enable switches** are full complementary **CMOS transmission gates (TGATEs)** rather than single-polarity pass FETs.
3. **Whole-ADC `−200°C` C+CC PEX result (`scripts/sim_adc_cryo_m200c.py`):** `7.52 mW` core (`8.06 mW` with internal `1.8 V` ref buf), `12.00 b` Phase-B ENOB, `83.0 dB` SFDR, all 18 stages settling cleanly up to `100 MS/s`.

---

## 2. Per-Channel SPI Configuration Register Map

Each ADC channel `ch ∈ [0..7]` (or `[0..15]` in the 16-channel shared-LVDS option) has an independent 8-bit configuration register **`REG_CH_CFG[ch]`** (default reset value `0x20` = active, static nominal bias, internal `1.8 V` reference buffer enabled):

| Bit(s) | Field | Default | Function |
|---|---|---|---|
| `[0]` | **`PDN_CH`** | `0` | **Per-Channel Full Powerdown.** `1` = opens all `3.3 V` & `1.8 V` TGATEs in `ch_pdn_bias_mux`, clamps local `VB_TAIL/NCAS → VSSA` and `VB_PCAS/REF → VDDA3P3/VDD18`, forces `EN_KEEP/LIN/BOOST/REF18/TIER_C = 0`, parks `PHI1 = PHI2 = 0 V`, and **parks `CLK_CH = 1.8 V`** (`CLK_CH = CLK_IN \| PDN_CH`). Total channel leakage = **`0.230 µW`** (`42,586×` reduction). |
| `[1]` | **`SLEEP_EN`** | `0` | **`PHI1` Sleep Mode (`S1–S3`).** `1` = drops `S1–S3` OTA bias to the `20%` `KEEP` leg during `PHI1` sampling (`EN_LIN = 0`), waking to full linear current on `PHI2` rising edge. |
| `[2]` | **`BOOST_EN`** | `0` | **`PHI2` Slew-Boost One-Shot (`S1–S3`).** `1` = fires the `35%` `BOOST` leg on `PHI2` rising edge via the internal 4-tap starved-inverter one-shot (`gigasphere_dyn_bias_ctrl_sky130`) for rapid initial slewing, then settles on `KEEP + LIN`. |
| `[4:3]` | **`BOOST_PW[1:0]`** | `00` | **One-Shot Slew-Boost Pulse Width Select** (4:1 CMOS TGATE mux selecting tap `0..3` of `L = 1.2 µm` starved delay chain). See Section 3 for post-layout PEX pulse widths (`1.84 / 2.92 / 4.28 / 5.22 ns`). |
| `[5]` | **`REF18_BUF_EN`** | `1` | **Internal `1.8 V` Reference Buffer Enable.** `1` = active negative-feedback unity-gain buffer (`0.46–0.51 mW`); `0` = true Hi-Z defeat (`0.003 nA` leakage) allowing external `VREFP_18 / VREFN_18 / VCM_18` override. |
| `[7:6]` | `RSVD` | `00` | Reserved for future per-channel calibration/test modes. |

### `DYN_MODE[1:0] = {BOOST_EN, SLEEP_EN}` Truth Table (`PDN_CH = 0`)

| `DYN_MODE` | Mode Name | `PHI1` Legs Active | `PHI2` Slew (One-Shot) | `PHI2` Linear Settle |
|---|---|---|---|---|
| `00` | **Static (Baseline)** | `KEEP + LIN` (`65%` of max = `1.0×` nom) | `KEEP + LIN` | `KEEP + LIN` |
| `01` | **Sleep Only** | `KEEP` (`20%`) | `KEEP + LIN` | `KEEP + LIN` |
| `10` | **Slew-Boost Only** | `KEEP + LIN` | `KEEP + LIN + BOOST` (`100%`) | `KEEP + LIN` |
| `11` | **Sleep + Slew-Boost** | `KEEP` (`20%`) | `KEEP + LIN + BOOST` (`100%`) | `KEEP + LIN` |

---

## 3. Verified Post-Layout Blocks (DRC, LVS & Magic C+CC PEX)

| Cell Name | Generator | Footprint (`µm`) | KLayout DRC | Magic+Netgen LVS | Role |
|---|---|---|---|---|---|
| `gigasphere_dyn_bias_ctrl_sky130` | [dyn_bias_ctrl_sky130.py](file:///Users/tito/Projects/sky130/generators/dyn_bias_ctrl_sky130.py) | `417.19 × 72.64` (`0.0303 mm²`) | **0** | **PASS** | Per-channel SPI decoder + 4-tap `L=1.2 µm` one-shot + complementary `EN/ENB` drivers |
| `gigasphere_ch_pdn_bias_mux_sky130` | [ch_pdn_bias_mux_sky130.py](file:///Users/tito/Projects/sky130/generators/ch_pdn_bias_mux_sky130.py) | `146.28 × 38.44` (`0.0056 mm²`) | **0** | **PASS** | Per-channel `3.3 V` + `1.8 V LVT` CMOS TGATE bias disconnect + rail-clamp mux |
| `gigasphere_tierA_telescopic_ota_dyn_sky130` | [telescopic_ota_dyn_sky130.py](file:///Users/tito/Projects/sky130/generators/telescopic_ota_dyn_sky130.py) | `198.32 × 107.04` (`0.0212 mm²`) | **0** | **PASS** | Symmetrically-gated 3-leg (`KEEP 20% / LIN 45% / BOOST 35%`) `M9` + `M7/M8` dynamic OTA |
| `gigasphere_vref18_buf_sky130` | [vref18_buffer_sky130.py](file:///Users/tito/Projects/sky130/generators/vref18_buffer_sky130.py) | `163.07 × 67.49` (`0.0110 mm²`) | **0** | **PASS** | Cryo-proof `3×` negative-feedback `1.8 V` reference buffer with Hi-Z defeat |

### Audit 1: 4-Tap One-Shot Pulse Widths (`gigasphere_dyn_bias_ctrl_sky130_pex_ccc.spice`, `40 fF` load)

| `BOOST_PW[1:0]` | `EN_BOOST` Pulse Width (`ns`) | `EN_BOOST` Peak (`V`) | `ENB_BOOST` Min (`V`) | Recommended Use |
|---|---|---|---|---|
| `00` | **1.840 ns** | `3.370 V` | `−0.082 V` | `65–100 MS/s` nominal (`~24%` of `7.7 ns` `PHI2`) |
| `01` | **2.920 ns** | `3.370 V` | `−0.082 V` | `40–65 MS/s` / high-`C_L` settling |
| `10` | **4.280 ns** | `3.370 V` | `−0.083 V` | Slow / cold / low-`I_bias` corners |
| `11` | **5.220 ns** | `3.370 V` | `−0.082 V` | Maximum slew-boost pulse |

### Audit 2: Symmetrically-Gated `M9 + M7/M8` Dynamic OTA + Controller PEX Co-Simulation

Driven directly by `gigasphere_dyn_bias_ctrl_sky130_pex_ccc.spice` at `65 MS/s` (`BOOST_PW = 00`, `1.84 ns`):

| Mode | `I_PHI1 (µA)` | `I_Boost Pk (µA)` | `I_Lin (µA)` | `I_Avg (µA)` | `P_OTA (mW)` | OTA Savings vs `00` |
|---|---|---|---|---|---|---|
| `00_static` | `745.2` | `748.3` | `744.9` | `749.0` | `2.472 mW` | baseline |
| `01_sleep` | `146.1` (`19.6%`) | `1845.6` | `963.8` | `383.4` | `1.265 mW` | **`−48.8%`** |
| `10_boost` | `473.0` | `1028.1` | `373.1` | `537.2` | `1.773 mW` | **`−28.3%`** |
| `11_both` | `146.1` (`19.6%`) | `1737.7` (`2.3×`) | `340.7` | `252.5` | `0.833 mW` | **`−66.3%`** |
| `PDN_CH = 1` | **`0.00`** | **`0.00`** | **`0.00`** | **`0.00`** | **`0.0000 mW`** | **`100%` (`2.74 nA` DC)** |

---

## 4. Complete Per-Channel `PDN_CH = 1` Shutdown Audit (Real Magic C+CC PEX)

### Architectural Finding: Bias-Tap Mux + Clock Parking (`CLK_CH = CLK_IN | PDN_CH`)
1. **Why bias-only powerdown works for all 17 OTAs:** Placing per-channel TGATE disconnect + rail-clamp switches inside `gigasphere_ch_pdn_bias_mux_sky130` shuts down all 17 OTAs in that channel (`S1–S3` `3.3 V` + `S4–S17` `1.8 V`) to `< 10 nA` with **zero series headroom switches inside the `1.8 V` Tier-C OTAs**.
2. **Critical Clock-Parking Rule discovered during Audit 3:**
   - Parking `CLK = 0 V` leaves the `1.8 V` Double-Tail sub-ADC comparators in reset (`OUTP = OUTN = 1.8 V`), which turns on **both** pull-down NMOS devices in the cross-coupled level shifters inside `CTRL_M1M2` simultaneously against their PMOS keepers — leaking `766.9 µA` per `3.3 V` stage (`2.30 mA` across `S1–S3`) and `36.2 µA` per `1.8 V` stage (`8.50 mW` total).
   - **Fix (zero extra transistors inside any stage):** Gate the per-channel comparator clock with a single OR gate **`CLK_CH = CLK_IN | PDN_CH`** (parking `CLK_CH = 1.8 V` in its complementary latched state `0 V / 1.8 V`), while parking `PHI1 = PHI2 = 0 V` (`PHI1B = PHI2B = VDD`).

### Block-by-Block Settled `PDN_CH = 1` Leakage (`scripts/sim_pdn_and_dyn_audit.py`, `27°C`, `tt`, Gear `50–99 ns` avg)

| Block (Magic C+CC PEX) | Count / Ch | `I(VDDA3P3)` | `I(VDD18)` | Power / Block | Status |
|---|---|---|---|---|---|
| `gigasphere_ch_pdn_bias_mux_sky130` | `1×` | `0.215 nA` | `2.467 nA` | `0.00515 µW` | **PASS** |
| `gigasphere_dyn_bias_ctrl_sky130` | `1×` | `1.183 nA` | `0.002 nA` | `0.00391 µW` | **PASS** |
| `gigasphere_tierA_telescopic_ota_dyn_sky130` | *(standalone)* | `2.743 nA` | `0.002 nA` | `0.00906 µW` | **PASS** |
| `S1` Full Stage (`gigasphere_moa_stage1_tierA_sky130`) | `1×` | `10.211 nA` | `0.119 nA` | `0.03391 µW` | **PASS** |
| `S2` Full Stage (`gigasphere_moa_stage2_tierB_sky130`) | `1×` | `8.842 nA` | `0.121 nA` | `0.02940 µW` | **PASS** |
| `S3` `1×` Handoff (`gigasphere_moa_stage3_tierB_1x_handoff_sky130`) | `1×` | `7.831 nA` | `0.123 nA` | `0.02606 µW` | **PASS** |
| `S4–S17` `1.8 V` LVTN Tier-C (`gigasphere_moa_stage4to17_tierC_1v8_sky130`) | `14×` | `0.003 nA` | `5.213 nA` | `0.00939 µW` ea | **PASS** |
| `S18` 2-bit Flash (`gigasphere_optA_stage18_flash_sky130`) | `1×` | `0.003 nA` | `0.115 nA` | `0.00022 µW` | **PASS** |
| `gigasphere_vref18_buf_sky130` (`EN_BUF = 0`) | `1×` | `0.003 nA` | `0.002 nA` | `0.00001 µW` | **PASS** |
| **TOTAL 18-STAGE CHANNEL (`PDN_CH = 1`)** | **1 channel** | **`28.33 nA`** | **`75.93 nA`** | **`0.230 µW`** | **PASS (`42,586×` cut vs `9.8 mW`)** |

*For an 8-channel chip with 7 channels powered down (`PDN_CH = 1`), total standby leakage of all 7 inactive channels combined is **`1.61 µW`** (`< 0.02%` of 1 active channel).*

---

## 5. Post-Layout C+CC vs. R+C+CC (`extresist`) & Tier-C `9:8` Upgrade (`65 MS/s`, `tt`, `27°C`)

### A. Tier-C `8:8` vs. `9:8` Head-to-Head (`gigasphere_moa_stage4to17_tierC_1v8_sky130`, Real Magic PEX)

> **Digital Calibration Requirement:** Because `9:8` has $G_{\text{ideal}} = 2.125$, the digital linear radix calibration weights **must allow $G > 2.0$** (no binary clamp) so `FF` / slow-clock corners never digitally overrange. Analog residue stays strictly inside $\pm 0.59\,V_{\text{ref}}$ at the comparator thresholds (`> 180 mV` offset margin on `1.8 V`).

| Case (Real Magic PEX) | `G_TierC @ 65M` | `P_14` | Raw Pipeline Bits | Calibrated `SNDR` | `ENOB` | `INL` (12b) | `DNL` (12b) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `8:8` C+CC (`27°C`) | `1.8490` | `7.25 mW` | `16.97 b` | `79.44 dB` | `12.90 b` | `0.28 LSB` | `0.18 LSB` |
| **`9:8` C+CC (`27°C`)** | **`1.9828`** | **`7.23 mW`** | **`18.39 b` (`+1.42 b`)** | **`79.51 dB`** | **`12.92 b`** | **`0.27 LSB`** | **`0.21 LSB`** |
| `8:8` R+C+CC (`27°C`) | `1.7966` | `7.22 mW` | `16.39 b` | `79.36 dB` | `12.89 b` | `0.28 LSB` | `0.19 LSB` |
| **`9:8` R+C+CC (`27°C`)** | **`1.9438`** | **`7.26 mW`** | **`17.98 b` (`+1.59 b`)** | **`79.48 dB`** | **`12.91 b`** | **`0.27 LSB`** | **`0.19 LSB`** |
| `8:8` C+CC (`−200°C`) | `1.4894` | `4.17 mW` | `12.61 b` | `77.76 dB` | `12.63 b` | `0.45 LSB` | `0.27 LSB` |
| **`9:8` C+CC (`−200°C`)** | **`1.6239`** | **`3.60 mW`** | **`14.35 b` (`+1.74 b`)** | **`78.97 dB`** | **`12.83 b`** | **`0.33 LSB`** | **`0.22 LSB`** |

### B. 4-Mode C+CC & Lowest-Power R+C+CC (`extresist`) Full 18-Stage Results ([sim_dyn_modes_enob_inl_rcc.py](file:///Users/tito/Projects/sky130/scripts/sim_dyn_modes_enob_inl_rcc.py))

| PEX / SPI Mode (`tt`, `27°C`, `65 MS/s`) | `G_S1` | `G_S2` | `P_18st` | `SNDR_B` | `SFDR_B` | `ENOB_B` | `INL` (12b) | `DNL` (12b) | Walden FoM |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| C+CC `00_static` (`1.50×`) | `1.917` | `1.853` | `17.19 mW` | `74.69 dB` | `82.1 dB` | `12.12 b` | `0.80 LSB` | `0.64 LSB` | `59.4 fJ/cs` |
| C+CC `01_sleep` (`0.20× → 1.50×`) | `1.951` | `1.852` | `14.98 mW` | `72.80 dB` | `81.1 dB` | `11.80 b` | `0.97 LSB` | `0.90 LSB` | `64.6 fJ/cs` |
| C+CC `10_boost` (`1.15× + 2.2×`) | `1.738` | `1.637` | `16.09 mW` | `73.67 dB` | `81.2 dB` | `11.95 b` | `0.85 LSB` | `0.62 LSB` | `62.5 fJ/cs` |
| R+C+CC `01_sleep` (`extresist`) | `1.865` | `1.838` | `15.12 mW` | `71.67 dB` | `78.8 dB` | `11.61 b` | `1.16 LSB` | `1.04 LSB` | `74.4 fJ/cs` |
| **R+C+CC `11_both` (`extresist`, `1.15×` settle)** | **`1.753`** | **`1.582`** | **`14.14 mW`** | **`75.36 dB`** | **`85.5 dB`** | **`12.23 b`** | **`0.70 LSB`** | **`0.81 LSB`** | **`45.3 fJ/cs`** |

---

## 6. Self-Contained Channel Macro, 8-Channel Bank & Pre-Integration Signoff

### A. Complete Macro Hierarchy (All 0 KLayout `sky130A_mr.drc`, All Leaf Macros Strict LVS PASS)

| Macro | Generator | Dimensions | KLayout DRC | Magic+Netgen LVS |
|---|---|---|---|---|
| `gigasphere_nonov_clk_gen_sky130` | [nonov_clk_gen_sky130.py](file:///Users/tito/Projects/sky130/generators/nonov_clk_gen_sky130.py) | `315.83 × 46.34 µm` (`0.0146 mm²`) | **0** | **PASS** |
| `gigasphere_dual_biasgen_sky130` | [dual_biasgen_sky130.py](file:///Users/tito/Projects/sky130/generators/dual_biasgen_sky130.py) | `120.18 × 34.94 µm` (`0.0042 mm²`) | **0** | **PASS** |
| **`gigasphere_adc_channel_macro_sky130`** | [adc_channel_and_8ch_bank_sky130.py](file:///Users/tito/Projects/sky130/generators/adc_channel_and_8ch_bank_sky130.py) | **`4147.32 × 801.06 µm` (`3.322 mm²`)** | **0** | Hierarchical |
| **`gigasphere_adc_8ch_bank_sky130`** | [adc_channel_and_8ch_bank_sky130.py](file:///Users/tito/Projects/sky130/generators/adc_channel_and_8ch_bank_sky130.py) | **`4.40 × 6.58 mm` (`28.95 mm²`)** | **0** | Modular 8-ch |

- **8-channel chip = 1 bank (`4.40 × 6.58 mm` ADC core)** — fits comfortably in a `6.5 × 8.5 mm` die inside QFN-88 with generous room for CSA/AAF + Digital Calibration + padring.
- **16-channel chip = 2 banks (`~8.9 × 6.6 mm` ADC core)** with independent `PDN_BANK[1:0]` and shared LVDS serializer.

### B. PVT Corner Signoff (`9:8` Tier-C, Real Magic C+CC PEX, `65 MS/s`, [sim_signoff_pvt_mc_16ch_vref.py](file:///Users/tito/Projects/sky130/scripts/sim_signoff_pvt_mc_16ch_vref.py))

| Corner | `G_S1` | `G_S2` | `G_S3` | `G_TC (9:8)` | Raw Bits | `P_18st` | `SNDR_B` | `ENOB_B` | `INL` (12b) | `DNL` (12b) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `TT / +27°C / nom` | `1.929` | `1.838` | `0.816` | `1.986` | `18.39 b` | `17.05 mW` | `79.43 dB` | **`12.90 b`** | **`0.27 LSB`** | **`0.21 LSB`** |
| `SS / +85°C / −5% VDD` | `2.147` | `1.497` | `0.539` | `1.725` | `14.81 b` | `12.76 mW` | `76.76 dB` | **`12.46 b`** | **`0.40 LSB`** | **`0.35 LSB`** |
| `FF / −40°C / +5% VDD` | `1.884` | `1.966` | `1.108` | `1.931` | `18.33 b` | `28.64 mW` | `80.03 dB` | **`13.00 b`** | **`0.28 LSB`** | **`0.24 LSB`** |
| `TT / −200°C / cryo` | `2.074` | `1.868` | `0.873` | `1.793` | `16.55 b` | `13.88 mW` | `79.62 dB` | **`12.93 b`** | **`0.34 LSB`** | **`0.31 LSB`** |

### C. Comparator Offset, 16-Channel `VREFP/VREFN` Recovery & M5 Power-Grid IR Drop

1. **Double-Tail Comparator Offset (SKY130 Pelgrom `A_Vt = 5.0/5.5 mV·µm`):** $\sigma_{V_{\text{os}}} = \mathbf{3.76\text{ mV}}$, $6\sigma = \mathbf{22.6\text{ mV}}$ — **`8.0×` smaller** than the `±180 mV` Tier-C `9:8` over-range margin (`18.8×` smaller than `±425 mV` on `S1–S3`).
2. **16-Channel `VREFP / VREFN` Reference Architecture Finding (16 cycles @ `65 MS/s` + QFN-88 bondwires):**
   - **Front-End (`VREFP_33 / VREFN_33`) & Back-End (`VREFP_18 / VREFN_18`) MUST BOTH use external reservoir caps + `1.0 Ω` on-chip damping per 8-channel bank at full `65 MS/s`:**
     - Undamped `0.08 Ω` bondwire + `640 pF` decap rings at `Q = 15` (`11.48 mV` end-of-`PHI2` error); and the `50 µA` Class-A internal `vref18_buf` slews out (`412 mV` droop) under continuous `65 MS/s` switching (`37 µA` average load/ch).
     - **With per-bank (8-ch/bank) external reservoir pins + `1.0 Ω` series damping + `320 pF/bank` on-chip MIM decap (`REF18_BUF_EN = 0` at `65 MS/s`):**
       - `VREFP_33 / VREFN_33` end-of-`PHI2` error = **`0.315 mV`** (peak droop `16.2 mV`).
       - `VREFP_18 / VREFN_18` end-of-`PHI2` error = **`0.243 mV`** (peak droop `12.2 mV`).
     - *(The internal `gigasphere_vref18_buf_sky130` remains on-chip for low-speed/test modes and defeats cleanly to `0.003 nA` Hi-Z when `REF18_BUF_EN = 0`.)*
3. **M5 Dual-Sided Power-Grid IR Drop (per 8-ch bank, `24 µm` vertical spines + `10 µm` channel rails):**
   - `VDDA3P3`: **`22.6 mV`** (`0.68%` of `3.3 V`)
   - `VDD18`: **`43.1 mV`** (`2.39%` of `1.8 V`, identical for 8-ch = 1 bank or 16-ch = 2 independent banks).

---

## 7. Co-Optimized 4th-Order Bessel-Thomson Anti-Aliasing Filter + S2D Driver (`gigasphere_aaf_bessel4_s2d_sky130`)

- **Topology:** Complete wired two-stage Multiple-Feedback (MFB) 4th-order Bessel-Thomson filter with **Single-Ended-to-Differential (S2D) conversion in Stage 2**, co-optimized with `gigasphere_csa_sky130` (`R1_1 = 5.65 µm` $\implies G_0 = \mathbf{3.007\text{ V/V}}$ on Magic C+CC PEX; upgraded `960 µA/side` Stage-2 driver + `1.0 pF` diff / `2× 0.6 pF` CM kickback bucket $\implies \mathbf{> 260\text{ V}/\mu\text{s}}$ large-signal slew rate).
- **Complete Physical Layout & Verification ([aaf_bessel4_s2d_sky130.py](file:///Users/tito/Projects/sky130/generators/aaf_bessel4_s2d_sky130.py)):**
  - **Full Macro (`gigasphere_aaf_bessel4_s2d_sky130`):** **`402.30 × 214.09 µm` (`0.0861 mm²`, `−9.6%` area)** — **0 KLayout `sky130A_mr.drc`**, **strict Magic + Netgen LVS PASS (`Circuits match uniquely!`)**, **Magic C+CC PEX (`67.5 KB`)**.
  - **Power, Noise & PDN:** **`5.787 mW`** active (`+27 °C`), `v_n,in = 216.1 µV_rms`, **`0.580 nA` (`0.0019 µW`)** in `PDN_CH = 1`.

---

## 8. HPGe Charge-Sensitive Amplifier, Replica Dummy CSA & Full-Chain Signoff

See **[CSA & Full-Chain Post-Layout Report](CSA_AND_FULL_CHAIN_REPORT.md)** for full topology trade-offs, swing/gain co-optimization, dummy-CSA analysis, and end-to-end `65 MS/s` PEX results:

- **`gigasphere_csa_sky130` ([csa_sky130.py](file:///Users/tito/Projects/sky130/generators/csa_sky130.py)):** **`268.54 × 137.49 µm` (`0.0369 mm²`)**, 2-stage NMOS-input ABBA common-centroid folded-cascode + rail-to-rail PMOS CS output stage (`W_f = 8.0 µm` uniform mirrors, `VSSA`/`VDDA3P3` perimeter MOSFET dummies, `C_F = 100 fF` MIM + `VSSA` dummy shields, charge-canceled `RST/RSTB`, cryo-safe `MP_RF1/2`). **0 DRC**, **strict LVS PASS**, C+CC & R+C+CC (`extresist`) PEX verified:
  - `+27 °C`: $A_0 = 76.4\text{ dB}$, $t_r = 6.72\text{ ns}$ (`7.70 ns` R+C+CC), `ENC = 987 / 852 e⁻ rms` (`2 µs / 6 µs`), `13.14 mW`, **`0.948 nA` in `PDN_CH = 1`**.
  - `−200 °C` (`73 K` cryo): **$A_0 = 99.0\text{ dB}$, `LG_UGBW = 151.4 MHz`, $t_r = 1.88\text{ ns}$, `ENC = 529 / 469 e⁻ rms` (`3.28 keV` electronic FWHM, `3.53 keV` total @ `1.332 MeV` $^{60}\text{Co}$)**, `11.64 mW`, **`0.702 nA` in `PDN_CH = 1`**.
- **`gigasphere_csa_dummy_ref_sky130` ([csa_sky130.py](file:///Users/tito/Projects/sky130/generators/csa_sky130.py)):** **`208.32 × 175.09 µm` (`0.0365 mm²`, shared `1` per `8` channels = `0.86 mW/ch`)**, `0.25×` replica CSA + `R_SHIFT` programmable bipolar baseline offset (`+6 dB` ADC range recovery) + `RC` noise filter (`68.1 µV_rms` $\implies +0.4\ e^-$ quadrature ENC impact!) + closed-loop unity buffer; **0 DRC**, **strict LVS PASS**, **`0.344 nA` in `PDN_CH = 1`**.
- **Complete Per-Channel Power (`CSA + Dummy/8 + AAF + 18-Stage ADC`):** **`33.93 mW/ch` (`27 °C`) / `28.93 mW/ch` (`−200 °C`)** active in ADC Mode `11_both`; **`0.235 µW/ch` (`144,000×` cut)** in `PDN_CH = 1`.
