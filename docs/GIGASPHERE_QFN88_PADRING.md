# GigaSphere 8-Channel `10 × 10 mm` QFN-88 Pad Ring Specification

**Target Package:** `10 × 10 mm` QFN-88 (`0.4 mm` lead pitch, 22 leads per side + exposed center thermal/ground e-pad)  
**Channel Count:** 8 Analog Channels (`QIN[7:0]`), 18-Stage Pipelined ADC + Per-Channel Digital Calibration + 16:1 DDR/SDR LVDS Serializer + Full 10-Pad Test Ring  
**Die Aspect Ratio Check (SKY130):** 8 channels of Option-2 MoA (`4.65 mm × 0.63 mm` per channel) → core height `~5.0–5.5 mm`, total die `~6.0 × 6.0 mm` (fits comfortably inside a `10 × 10 mm` QFN-88 `~7.0 × 7.0 mm` flag with clean `~1.5–2.0 mm` bondwires!).

---

## 1. Noise-Domain Floorplan (Counter-Clockwise Pin Numbering)

- **West Edge (Pins 1–22):** Quiet Analog Inputs `QIN[0:7]` (every input flanked by `VSSA` guard pins) + `ADC_TEST_P/N` + `VDDA3P3`.
- **South Edge (Pins 23–44):** External Reference & Reservoir Bypass (`VREF_1P25`, `VREFP_EXT`, `VREFN_EXT`, `VCMO_EXT`, `VCMI_EXT`), `RBIAS`, Analog Monitors (`PAD_VMON_P/N`, `PAD_IMON`), and the 5-pin Isolated Tier-A Test OTA (`PAD_TOTA_*`).
- **East Edge (Pins 45–66):** High-Speed LVDS Data Outputs (`DOUT[0:6]_P/N`, `DCLK_P/N`) interleaved with `VSSD` and `VDD_IO_1P8`.
- **North Edge (Pins 67–88):** `DOUT7_P/N` (NE corner), Master Clock (`CLK_P/N`), Global Reset (`RST_N`), Mode-0 SPI (`SPI_CS_N`, `SPI_SCLK`, `SPI_POSI`, `SPI_PISO`), Dual-Mode Digital Monitor (`PAD_DMON_0/1`), and Digital Core Power (`VDDD1P8`, `VDDD3P3`, `VDD_IO_3P3`, `VSSD`).
- **Exposed Center Paddle (`EPAD`):** Quiet analog ground (`VSSA`) — multiple short down-bonds from the die `VSSA` ring directly to `EPAD` for ultra-low-inductance reference & OTA return.

---

## 2. Complete 88-Pin Allocation Table (22 Pins per Side)

| West (1–22) | Pad Name | South (23–44) | Pad Name | East (45–66) | Pad Name | North (67–88) | Pad Name |
| :---: | :--- | :---: | :--- | :---: | :--- | :---: | :--- |
| 1 | `VDDA3P3` | 23 | `VSSA` | 45 | `VSSD` | 67 | `DOUT7_P` |
| 2 | `VSSA` | 24 | `VREF_1P25` | 46 | `VDD_IO_1P8` | 68 | `DOUT7_N` |
| 3 | `QIN<0>` | 25 | `VSSA` | 47 | `DOUT0_P` | 69 | `VSSD` |
| 4 | `VSSA` | 26 | `VREFP_EXT` | 48 | `DOUT0_N` | 70 | `VDDD1P8` |
| 5 | `QIN<1>` | 27 | `VREFN_EXT` | 49 | `DOUT1_P` | 71 | `VDDD1P8` |
| 6 | `VSSA` | 28 | `VSSA` | 50 | `DOUT1_N` | 72 | `VSSD` |
| 7 | `QIN<2>` | 29 | `VCMO_EXT` | 51 | `VSSD` | 73 | `CLK_P` |
| 8 | `VSSA` | 30 | `VCMI_EXT` | 52 | `DOUT2_P` | 74 | `CLK_N` |
| 9 | `QIN<3>` | 31 | `RBIAS` | 53 | `DOUT2_N` | 75 | `VSSD` |
| 10 | `VSSA` | 32 | `VDDA3P3` | 54 | `DOUT3_P` | 76 | `VDDD3P3` |
| 11 | `VDDA3P3` | 33 | `VDDA3P3` | 55 | `DOUT3_N` | 77 | `RST_N` |
| 12 | `VSSA` | 34 | `VSSA` | 56 | `DCLK_P` | 78 | `SPI_CS_N` |
| 13 | `QIN<4>` | 35 | `PAD_VMON_P` | 57 | `DCLK_N` | 79 | `SPI_SCLK` |
| 14 | `VSSA` | 36 | `PAD_VMON_N` | 58 | `VSSD` | 80 | `SPI_POSI` |
| 15 | `QIN<5>` | 37 | `PAD_IMON` | 59 | `DOUT4_P` | 81 | `SPI_PISO` |
| 16 | `VSSA` | 38 | `VSSA` | 60 | `DOUT4_N` | 82 | `VSSD` |
| 17 | `QIN<6>` | 39 | `PAD_TOTA_INP` | 61 | `DOUT5_P` | 83 | `VDD_IO_3P3` |
| 18 | `VSSA` | 40 | `PAD_TOTA_INN` | 62 | `DOUT5_N` | 84 | `PAD_DMON_0` |
| 19 | `QIN<7>` | 41 | `PAD_TOTA_VCMFB` | 63 | `VDD_IO_1P8` | 85 | `PAD_DMON_1` |
| 20 | `VSSA` | 42 | `PAD_TOTA_OUTP` | 64 | `DOUT6_P` | 86 | `VDDD1P8` |
| 21 | `ADC_TEST_P` | 43 | `PAD_TOTA_OUTN` | 65 | `DOUT6_N` | 87 | `VDDD1P8` |
| 22 | `ADC_TEST_N` | 44 | `VDDA3P3` | 66 | `VSSD` | 88 | `VDDD3P3` |

---

## 3. Pad Count Summary & Supply Budget

| Domain | Pad Names | Count | Notes / Current Budget |
| :--- | :--- | :---: | :--- |
| **Analog Inputs** | `QIN[7:0]`, `ADC_TEST_P/N` | 10 | Every `QIN` flanked by `VSSA` shields on West edge |
| **Reference & Bias** | `VREF_1P25`, `VREFP_EXT`, `VREFN_EXT`, `VCMO_EXT`, `VCMI_EXT`, `RBIAS` | 6 | `100 nF` SE + `1 µF` diff across `VREFP_EXT`/`VREFN_EXT` (Pins 26–27 adjacent!) |
| **LVDS Data Out** | `DOUT[7:0]_P/N`, `DCLK_P/N` | 18 | `100 Ω` diff termination at FPGA RX; `DCLK` centered on East edge |
| **Clock, Reset, SPI** | `CLK_P/N`, `RST_N`, `SPI_CS_N`, `SPI_SCLK`, `SPI_POSI`, `SPI_PISO` | 7 | `CLK_P/N` flanked by `VSSD` (Pins 72 & 75) |
| **Test & Monitor Ring** | `PAD_VMON_P/N`, `PAD_IMON`, `PAD_DMON_0/1`, `PAD_TOTA_*` (5) | 10 | Full 10-pad GigaSphere test ring preserved |
| **Analog Power & GND** | `VDDA3P3` (5), `VSSA` (15) + `EPAD` | 20 | `~160 mA` max (`20 mW/ch × 8 ch`) → `~32 mA/pad` on `VDDA3P3` |
| **Digital & I/O Power** | `VDDD3P3` (2), `VDDD1P8` (4), `VDD_IO_1P8` (2), `VDD_IO_3P3` (1), `VSSD` (8) | 17 | Clean domain separation from analog `VDDA3P3`/`VSSA` |
| **TOTAL** | **88 Leads + Exposed `EPAD`** | **88** | **Zero features dropped** |

---

## 4. Package & Bonding Guidelines (`10 × 10 mm` QFN-88)
- **Adjacent `VREFP_EXT` / `VREFN_EXT` (Pins 26–27):** Placed immediately adjacent on the South edge so the external `1 µF` C0G differential reservoir capacitor mounts with minimal loop inductance (`< 2 nH`).
- **Adjacent `VDDA3P3` Double-Bond Pair (Pins 32–33):** Directly feeds the shared reference buffer (`refgen_opt3_extcap_ldo`) and front-end Stage-1/2 analog supply trunk.
- **`EPAD` Down-Bonds:** Place at least 8–12 short down-bonds around the West and South perimeter of the die `VSSA` ring directly onto the QFN-88 exposed paddle; tie `VSSD` to `VSSA` at a single star point on the PCB directly beneath the package.
- **Cryogenic (`77 K`) Note:** QFN-88 leadless packages with copper leadframes and silver-filled epoxy die attach are well-suited for `77 K` cycling when paired with matched-CTE PCB solder-mask openings and stress-relieved `EPAD` vias.
