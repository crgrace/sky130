#!/usr/bin/env python3
"""Post-Layout Magic C+CC PEX Verification Suite:
  1. SPI + 4-Tap One-Shot Dynamic-Bias Controller (`gigasphere_dyn_bias_ctrl_sky130_pex_ccc.spice`)
  2. Symmetrically-Gated M9+M7/M8 Dynamic OTA (`gigasphere_tierA_telescopic_ota_dyn_sky130_pex_ccc.spice`)
     driven DIRECTLY by the controller PEX across Modes 00 / 01 / 10 / 11 + PDN_CH=1
  3. Complete Per-Channel `PDN_CH = 1` Powerdown Leakage Audit across EVERY block in the
     18-stage K=3 GigaSphere channel driven via `gigasphere_ch_pdn_bias_mux_sky130_pex_ccc.spice`!
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON, read_subckt_header
from scripts.sim_crowbar_and_exp3_pex import solve_biasgen_lscaled

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def _run_ngspice(deck: str) -> tuple[int, str]:
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        cir = tdp / "sim.cir"
        cir.write_text(deck, encoding="utf-8")
        p = subprocess.run(["ngspice", "-b", str(cir)], cwd=td, capture_output=True, text=True)
        return p.returncode, p.stdout + "\n" + p.stderr


def _map_inst(sp: Path, node_map: dict[str, str], inst_name: str = "XDUT") -> str:
    sname, ports = read_subckt_header(sp)
    mapped = [node_map.get(p.upper(), f"nc_{p}") for p in ports]
    return f"{inst_name} " + " ".join(mapped) + f" {sname}"


# =============================================================================
# AUDIT 1: 4-Tap One-Shot Pulse Widths + Controller Truth Table (Real PEX)
# =============================================================================
def audit_one_shot_controller() -> dict:
    ctrl_sp = SCRATCH / "gigasphere_dyn_bias_ctrl_sky130_pex_ccc.spice"
    results = {}
    for pw_code in range(4):
        pw0 = 3.3 if (pw_code & 1) else 0.0
        pw1 = 3.3 if (pw_code & 2) else 0.0
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            tr_f = tdp / "tr.txt"
            inst = _map_inst(
                ctrl_sp,
                {
                    "VDDA3P3": "vdd", "VSSA": "0", "PHI2_IN": "phi2",
                    "PDN_CH": "pdn", "SLEEP_EN": "sleep_en", "BOOST_EN": "boost_en",
                    "BOOST_PW0": "pw0", "BOOST_PW1": "pw1", "REF18_BUF_EN": "ref_en",
                    "EN_KEEP": "en_k", "ENB_KEEP": "enb_k",
                    "EN_LIN": "en_l", "ENB_LIN": "enb_l",
                    "EN_BOOST": "en_b", "ENB_BOOST": "enb_b",
                    "EN_REF18": "en_r", "ENB_REF18": "enb_r",
                    "EN_TIER_C": "en_c", "ENB_TIER_C": "enb_c",
                },
                "XCTRL",
            )
            deck = f"""* Audit 1: One-Shot Pulse Width PW={pw_code:02b}
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{ctrl_sp}"
VDD vdd 0 DC 3.3
Vpdn pdn 0 DC 0
Vslp sleep_en 0 DC 3.3
Vbst boost_en 0 DC 3.3
Vpw0 pw0 0 DC {pw0}
Vpw1 pw1 0 DC {pw1}
Vref ref_en 0 DC 3.3
Vphi2 phi2 0 PWL(0 0 2.0n 0 2.1n 3.3 9.7n 3.3 9.8n 0 15n 0)
{inst}
* Realistic gate loads (~40 fF each)
Ck en_k 0 40f
Ckb enb_k 0 40f
Cl en_l 0 40f
Clb enb_l 0 40f
Cb en_b 0 40f
Cbb enb_b 0 40f
.tran 20p 12n
.control
run
set wr_singlescale
set wr_vecnames
wrdata {tr_f} v(phi2) v(en_k) v(en_l) v(en_b) v(enb_b) i(VDD)
quit
.endc
.end
"""
            (tdp / "sim.cir").write_text(deck, encoding="utf-8")
            subprocess.run(["ngspice", "-b", str(tdp / "sim.cir")], cwd=td, capture_output=True, text=True, check=True)
            d = np.loadtxt(tr_f, skiprows=1)
            t = d[:, 0]
            en_b, enb_b = d[:, 4], d[:, 5]
            above = t[en_b > 1.65]
            pw_ns = float((above[-1] - above[0]) * 1e9) if len(above) >= 2 else 0.0
            en_b_peak = float(np.max(en_b))
            enb_b_min = float(np.min(enb_b))
            results[f"{pw_code:02b}"] = {"pw_ns": round(pw_ns, 3), "en_b_max_V": round(en_b_peak, 3), "enb_b_min_V": round(enb_b_min, 3)}
    return results


# =============================================================================
# AUDIT 2: Symmetrically-Gated M9+M7/M8 Dynamic OTA + Controller PEX Co-Sim
# =============================================================================
def audit_symmetric_dynamic_ota(b_nom: dict) -> dict:
    ctrl_sp = SCRATCH / "gigasphere_dyn_bias_ctrl_sky130_pex_ccc.spice"
    ota_sp = SCRATCH / "gigasphere_tierA_telescopic_ota_dyn_sky130_pex_ccc.spice"
    modes = {
        "00_static": (0.0, 0.0, 0.0, 0.0, 0.0),   # pdn, slp, bst, pw0, pw1
        "01_sleep":  (0.0, 3.3, 0.0, 0.0, 0.0),
        "10_boost":  (0.0, 0.0, 3.3, 0.0, 0.0),   # PW=00 (1.84 ns)
        "11_both":   (0.0, 3.3, 3.3, 0.0, 0.0),   # PW=00 (1.84 ns)
        "PDN_CH=1":  (3.3, 3.3, 3.3, 0.0, 0.0),
    }
    out = {}
    for mname, (pdn, slp, bst, pw0, pw1) in modes.items():
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            tr_f = tdp / "tr.txt"
            inst_c = _map_inst(
                ctrl_sp,
                {
                    "VDDA3P3": "vdd_c", "VSSA": "0", "PHI2_IN": "phi2",
                    "PDN_CH": "pdn", "SLEEP_EN": "slp", "BOOST_EN": "bst",
                    "BOOST_PW0": "pw0", "BOOST_PW1": "pw1", "REF18_BUF_EN": "ref_en",
                    "EN_KEEP": "en_k", "ENB_KEEP": "enb_k",
                    "EN_LIN": "en_l", "ENB_LIN": "enb_l",
                    "EN_BOOST": "en_b", "ENB_BOOST": "enb_b",
                    "EN_REF18": "en_r", "ENB_REF18": "enb_r",
                    "EN_TIER_C": "en_c", "ENB_TIER_C": "enb_c",
                },
                "XCTRL",
            )
            inst_o = _map_inst(
                ota_sp,
                {
                    "VDDA3P3": "vdd_o", "VSSA": "0",
                    "INP": "inp", "INN": "inn", "OUTP": "outp", "OUTN": "outn",
                    "VB_TAIL": "vbtail", "VB_NCAS": "vbncas", "VB_PCAS": "vbpcas", "VB_PLOAD": "vbpload",
                    "EN_KEEP": "en_k", "ENB_KEEP": "enb_k",
                    "EN_LIN": "en_l", "ENB_LIN": "enb_l",
                    "EN_BOOST": "en_b", "ENB_BOOST": "enb_b",
                },
                "XOTA",
            )
            # Gate PHI2_IN to 0 when PDN_CH = 1 (channel clock-gated in powerdown)
            phi2_src = "Vphi2 phi2 0 DC 0" if pdn > 1.0 else "Vphi2 phi2 0 PWL(0 0 8.0n 0 8.1n 3.3 15.8n 3.3 15.9n 0 24.0n 0)"
            # Realistic 100 MHz single-pole CMFB holding quiescent V_CMO = 1.65 V (unconditionally stable!)
            deck = f"""* Audit 2: Symmetric M9+M7/M8 Dynamic OTA + Controller PEX ({mname})
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12 rshunt=1e12
.include "{ctrl_sp}"
.include "{ota_sp}"

VDD_C vdd_c 0 DC 3.3
VDD_O vdd_o 0 DC 3.3
Vpdn pdn 0 DC {pdn}
Vslp slp 0 DC {slp}
Vbst bst 0 DC {bst}
Vpw0 pw0 0 DC {pw0}
Vpw1 pw1 0 DC {pw1}
Vref ref_en 0 DC 3.3
{phi2_src}

Vbt vbtail 0 DC {b_nom['v_b_tail']:.5f}
Vbnc vbncas 0 DC {b_nom['v_b_ncas']:.5f}
Vbpc vbpcas 0 DC {b_nom['v_b_pcas']:.5f}
* Single-pole CMFB (f_p ~ 80 MHz, gain = 10) holding quiescent V_CMO = 1.65V
Ecmfb vb_cm_raw 0 VOL = '{b_nom['v_b_pload']:.5f} + 10*(0.5*(v(outp)+v(outn)) - 1.65)'
Rcmfb vb_cm_raw vbpload 1k
Ccmfb vbpload 0 2p

Vinp inp 0 DC 1.65
Vinn inn 0 DC 1.65
* 500 fF MDAC load caps + 100k differential feedback
Clp outp 0 500f
Cln outn 0 500f
Rdp outp vcm_ref 100k
Rdn outn vcm_ref 100k
Vvcm vcm_ref 0 DC 1.65

{inst_c}
{inst_o}

.tran 25p 20n
.control
run
set wr_singlescale
set wr_vecnames
wrdata {tr_f} v(phi2) v(outp) v(outn) i(VDD_O) i(VDD_C) v(en_b)
quit
.endc
.end
"""
            (tdp / "sim.cir").write_text(deck, encoding="utf-8")
            subprocess.run(["ngspice", "-b", str(tdp / "sim.cir")], cwd=td, capture_output=True, text=True, check=True)
            d = np.loadtxt(tr_f, skiprows=1)
            t = d[:, 0]
            vcmo = 0.5 * (d[:, 2] + d[:, 3])
            i_ota = -d[:, 4]
            i_ctrl = -d[:, 5]

            # PHI1 sleep window [4n..7.8n], Boost peak [8.2n..9.2n], Linear settle [12n..15.5n], Full cycle [4.0n..19.4n]
            m_phi1 = (t >= 4.0e-9) & (t <= 7.8e-9)
            m_bst  = (t >= 8.2e-9) & (t <= 9.2e-9)
            m_lin  = (t >= 12.0e-9) & (t <= 15.5e-9)
            m_cyc  = (t >= 4.0e-9) & (t <= 19.4e-9)
            m_wake = (t >= 8.0e-9) & (t <= 14.0e-9)

            i_phi1 = float(np.mean(i_ota[m_phi1]))
            i_bst  = float(np.max(i_ota[m_bst]))
            i_lin  = float(np.mean(i_ota[m_lin]))
            i_avg  = float(np.trapezoid(i_ota[m_cyc], t[m_cyc]) / (t[m_cyc][-1] - t[m_cyc][0]))
            i_ctrl_avg = float(np.trapezoid(i_ctrl[m_cyc], t[m_cyc]) / (t[m_cyc][-1] - t[m_cyc][0]))
            vcmo_ref = float(np.mean(vcmo[m_lin]))
            vcmo_glitch_mv = float(np.max(np.abs(vcmo[m_wake] - vcmo_ref)) * 1e3)

            out[mname] = {
                "i_phi1_uA": round(i_phi1 * 1e6, 3),
                "i_boost_pk_uA": round(i_bst * 1e6, 3),
                "i_lin_uA": round(i_lin * 1e6, 3),
                "i_avg_uA": round(i_avg * 1e6, 3),
                "p_ota_mW": round(i_avg * 3.3 * 1e3, 4),
                "p_ctrl_uW": round(i_ctrl_avg * 3.3 * 1e6, 2),
                "vcmo_glitch_mV": round(vcmo_glitch_mv, 1),
            }
    return out


# =============================================================================
# AUDIT 3: Full Per-Channel `PDN_CH = 1` Powerdown Audit Across EVERY Block
# =============================================================================
def audit_full_channel_pdn(b33: dict, b18: dict) -> dict:
    mux_sp = SCRATCH / "gigasphere_ch_pdn_bias_mux_sky130_pex_ccc.spice"
    ctrl_sp = SCRATCH / "gigasphere_dyn_bias_ctrl_sky130_pex_ccc.spice"
    ota_dyn_sp = SCRATCH / "gigasphere_tierA_telescopic_ota_dyn_sky130_pex_ccc.spice"
    s1_sp = SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice"
    s2_sp = SCRATCH / "gigasphere_moa_stage2_tierB_sky130_pex_ccc.spice"
    s3_sp = SCRATCH / "gigasphere_moa_stage3_tierB_1x_handoff_sky130_pex_ccc.spice"
    s4_sp = SCRATCH / "gigasphere_moa_stage4to17_tierC_1v8_sky130_pex_ccc.spice"
    s18_sp = CIRCUITS / "gigasphere_optA_stage18_flash_sky130.spice"
    vref_sp = SCRATCH / "gigasphere_vref18_buf_sky130_pex_ccc.spice"

    # First measure exact clamped bias outputs of `ch_pdn_bias_mux` when PDN_CH = 1!
    def _op_block(name: str, extra_inc: list[Path], body: str, vdd33_node: str = "vdd33", vdd18_node: str = "vdd18") -> dict:
        incs = "\n".join(f'.include "{p}"' for p in extra_inc)
        deck = f"""* PDN_CH=1 Settled Leakage Audit: {name}
.lib "{PDK_LIB}" tt
.temp 27
.options method=gear reltol=1e-4 abstol=1e-13 vntol=1e-6 gmin=1e-13 rshunt=1e12
{incs}
VDD33 {vdd33_node} 0 DC 3.3
VDD18 {vdd18_node} 0 DC 1.8
Vclk_park clk_park 0 PWL(0 0 1.0n 0 1.1n 1.8 100.0n 1.8)
{body}
.tran 500p 100.0n
.control
run
meas tran i33_end avg i(VDD33) from=50.0n to=99.0n
meas tran i18_end avg i(VDD18) from=50.0n to=99.0n
quit
.endc
.end
"""
        rc, out = _run_ngspice(deck)
        i33, i18 = 0.0, 0.0
        for line in out.splitlines():
            low = line.lower().strip()
            if low.startswith("i33_end") and "=" in low:
                i33 = -float(low.split("=")[1].split()[0])
            elif low.startswith("i18_end") and "=" in low:
                i18 = -float(low.split("=")[1].split()[0])
        if rc != 0 or "failed" in out.lower():
            raise RuntimeError(f"PDN audit failed on {name}:\n{out[-800:]}")
        return {
            "i33_nA": round(i33 * 1e9, 3),
            "i18_nA": round(i18 * 1e9, 3),
            "p_uW": round((i33 * 3.3 + i18 * 1.8) * 1e6, 5),
        }

    mux_inst = _map_inst(
        mux_sp,
        {
            "VDDA3P3": "vdd33_mux", "VDD18": "vdd18_mux", "VSSA": "0",
            "PDN_CH": "pdn33", "PDNB_CH": "pdnb33",
            "PDN_18": "pdn18", "PDNB_18": "pdnb18",
            "VB_TAIL_G": "vbt33_g", "VB_NCAS_G": "vbnc33_g", "VB_PCAS_G": "vbpc33_g", "VB_REF_G": "vbr33_g",
            "VB_TAIL": "vbt33", "VB_NCAS": "vbnc33", "VB_PCAS": "vbpc33", "VB_REF": "vbr33",
            "VB_TAIL_18_G": "vbt18_g", "VB_NCAS_18_G": "vbnc18_g", "VB_PCAS_18_G": "vbpc18_g", "VB_REF_18_G": "vbr18_g",
            "VB_TAIL_18": "vbt18", "VB_NCAS_18": "vbnc18", "VB_PCAS_18": "vbpc18", "VB_REF_18": "vbr18",
        },
        "XMUX",
    )
    mux_drv = f"""
VDD33_MUX vdd33_mux 0 DC 3.3
VDD18_MUX vdd18_mux 0 DC 1.8
Vpdn33  pdn33  0 DC 3.3
Vpdnb33 pdnb33 0 DC 0
Vpdn18  pdn18  0 DC 1.8
Vpdnb18 pdnb18 0 DC 0
Vg_t33 vbt33_g 0 DC {b33['v_b_tail']:.5f}
Vg_n33 vbnc33_g 0 DC {b33['v_b_ncas']:.5f}
Vg_p33 vbpc33_g 0 DC {b33['v_b_pcas']:.5f}
Vg_r33 vbr33_g 0 DC {b33['v_b_pload']:.5f}
Vg_t18 vbt18_g 0 DC {b18['v_b_tail']:.5f}
Vg_n18 vbnc18_g 0 DC {b18['v_b_ncas']:.5f}
Vg_p18 vbpc18_g 0 DC {b18['v_b_pcas']:.5f}
Vg_r18 vbr18_g 0 DC {b18['v_b_pload']:.5f}
{mux_inst}
"""
    results = {}

    # 1. Bias-Tap Powerdown Mux itself
    results["ch_pdn_bias_mux (PEX)"] = _op_block(
        "ch_pdn_bias_mux",
        [mux_sp],
        mux_drv.replace("VDD33_MUX vdd33_mux", "*").replace("VDD18_MUX vdd18_mux", "*").replace("vdd33_mux", "vdd33").replace("vdd18_mux", "vdd18"),
    )

    # 2. SPI + One-Shot Controller (PDN_CH = 1)
    ctrl_inst = _map_inst(
        ctrl_sp,
        {
            "VDDA3P3": "vdd33", "VSSA": "0", "PHI2_IN": "0",
            "PDN_CH": "vdd33", "SLEEP_EN": "vdd33", "BOOST_EN": "vdd33",
            "BOOST_PW0": "vdd33", "BOOST_PW1": "0", "REF18_BUF_EN": "vdd33",
            "EN_KEEP": "en_k", "ENB_KEEP": "enb_k", "EN_LIN": "en_l", "ENB_LIN": "enb_l",
            "EN_BOOST": "en_b", "ENB_BOOST": "enb_b", "EN_REF18": "en_r", "ENB_REF18": "enb_r",
            "EN_TIER_C": "en_c", "ENB_TIER_C": "enb_c",
        },
        "XCTRL",
    )
    results["dyn_bias_ctrl (PEX)"] = _op_block("dyn_bias_ctrl", [ctrl_sp], ctrl_inst)

    # 3. Dynamic OTA (PDN_CH = 1: all EN=0, ENB=3.3V, biases clamped via mux)
    ota_inst = _map_inst(
        ota_dyn_sp,
        {
            "VDDA3P3": "vdd33", "VSSA": "0",
            "INP": "vcm33", "INN": "vcm33", "OUTP": "outp", "OUTN": "outn",
            "VB_TAIL": "vbt33", "VB_NCAS": "vbnc33", "VB_PCAS": "vbpc33", "VB_PLOAD": "vbr33",
            "EN_KEEP": "0", "ENB_KEEP": "vdd33", "EN_LIN": "0", "ENB_LIN": "vdd33",
            "EN_BOOST": "0", "ENB_BOOST": "vdd33",
        },
        "XOTA",
    )
    results["S1_ota_dyn (PEX)"] = _op_block("S1_ota_dyn", [mux_sp, ota_dyn_sp], mux_drv + "\nVvcm33 vcm33 0 DC 1.65\n" + ota_inst)

    # Helper for full stages (S1, S2, S3, S4-17) driven by real `ch_pdn_bias_mux` PEX with clocks parked!
    def _stage_map(is_1v8: bool) -> dict[str, str]:
        return {
            "VSSA": "0", "VDDA3P3": "vdd33", "VDD18": "vdd18",
            "VIN_P": "vcm18" if is_1v8 else "vcm33", "VIN_N": "vcm18" if is_1v8 else "vcm33",
            "OUTP": "outp", "OUTN": "outn",
            "VB_TAIL": "vbt18" if is_1v8 else "vbt33",
            "VB_NCAS": "vbnc18" if is_1v8 else "vbnc33",
            "VB_PCAS": "vbpc18" if is_1v8 else "vbpc33",
            "VB_PLOAD": "vbr18" if is_1v8 else "vbr33",
            "VB_REF": "vbr18" if is_1v8 else "vbr33",
            "VCMO": "vcm18" if is_1v8 else "vcm33",
            "VREFP": "vrefp18" if is_1v8 else "vrefp33",
            "VREFN": "vrefn18" if is_1v8 else "vrefn33",
            "VCM": "vcm18" if is_1v8 else "vcm33",
            "VCALP": "vcm33", "VCALN": "vcm33", "MCAL_P": "vcm33", "MCAL_N": "vcm33",
            "REF_LO": "reflo", "REF_HI": "refhi",
            # Clocks parked in PDN_CH = 1: PHI1=0, PHI2=0, CLK parked HIGH (1.8V latched state = zero level-shifter crowbar!)
            "PHI1": "0", "PHI1B": "vdd18" if is_1v8 else "vdd33",
            "PHI1E": "0", "PHI1EB": "vdd18" if is_1v8 else "vdd33",
            "PHI2": "0", "PHI2B": "vdd18" if is_1v8 else "vdd33",
            "CLK": "clk_park",
            "FORCE_CM": "0", "CAL_EN": "0", "CAL_SEL": "0", "MCAL_EN": "0",
            "OUTP_LO": "olp", "OUTN_LO": "oln", "OUTP_HI": "ohp", "OUTN_HI": "ohn",
        }

    refs = """
Vvcm33   vcm33   0 DC 1.65
Vvrefp33 vrefp33 0 DC 2.65
Vvrefn33 vrefn33 0 DC 0.65
Vvcm18   vcm18   0 DC 0.90
Vvcm18p  vcm18_p 0 DC 0.92
Vvcm18n  vcm18_n 0 DC 0.88
Vvrefp18 vrefp18 0 DC 1.35
Vvrefn18 vrefn18 0 DC 0.45
Vreflo   reflo   0 DC 0.7875
Vrefhi   refhi   0 DC 1.0125
"""
    for lbl, sp_p, is18 in [
        ("S1_full_stage (PEX)", s1_sp, False),
        ("S2_full_stage (PEX)", s2_sp, False),
        ("S3_1x_handoff (PEX)", s3_sp, False),
        ("S4..S17_tierC_1v8_1x (PEX)", s4_sp, True),
    ]:
        inst = _map_inst(sp_p, _stage_map(is18), "XSTG")
        results[lbl] = _op_block(lbl, [mux_sp, sp_p], mux_drv + refs + "\n" + inst)

    # 8. Stage 18 2-bit Flash (CLK = 0)
    s18_inst = _map_inst(
        s18_sp,
        {
            "VSSA": "0", "VDD18": "vdd18", "VDDA3P3": "vdd33",
            "VIN_P": "vcm18_p", "VIN_N": "vcm18_n", "CLK": "clk_park",
            "REF_L": "reflo", "REF_M": "vcm18", "REF_H": "refhi",
            "OUTP_L": "olp", "OUTN_L": "oln", "OUTP_M": "omp", "OUTN_M": "omn", "OUTP_H": "ohp", "OUTN_H": "ohn",
        },
        "XFLASH",
    )
    results["S18_flash_2b"] = _op_block("S18_flash_2b", [s18_sp], refs + "\n" + s18_inst)

    # 9. Internal 1.8 V Reference Buffer (EN_BUF = 0, ENB_BUF = 3.3 V)
    vref_inst = _map_inst(
        vref_sp,
        {
            "VDDA3P3": "vdd33", "VSSA": "0",
            "EN_BUF": "0", "ENB_BUF": "vdd33",
            "VIN_REFP": "vrefp18", "VIN_REFN": "vrefn18", "VIN_VCM": "vcm18",
            "VREFP_18": "vo_p", "VREFN_18": "vo_n", "VCM_18": "vo_c",
            "VB_N": "vbt33", "VB_P": "vbr33",
        },
        "XVREF",
    )
    results["vref18_buf (PEX, EN=0)"] = _op_block("vref18_buf", [mux_sp, vref_sp], mux_drv + refs + "\n" + vref_inst)

    return results


def main() -> None:
    print("=" * 100)
    print("GIGASPHERE SKY130 POST-LAYOUT MAGIC C+CC PEX AUDIT: ONE-SHOTS, SYMMETRIC DYNAMIC OTA, & FULL PDN_CH")
    print("=" * 100)

    print("\n--- AUDIT 1: 4-Tap One-Shot Pulse Widths (gigasphere_dyn_bias_ctrl_sky130_pex_ccc.spice) ---")
    pw_res = audit_one_shot_controller()
    print(f"{'BOOST_PW[1:0]':<16} {'EN_BOOST Pulse (ns)':>20} {'EN_BOOST Peak (V)':>18} {'ENB_BOOST Min (V)':>18}")
    print("-" * 76)
    for k, v in pw_res.items():
        print(f"{k:<16} {v['pw_ns']:>20.3f} {v['en_b_max_V']:>18.3f} {v['enb_b_min_V']:>18.3f}")

    # Nominal 3.3V (1.5x) and 1.8V bias voltages
    sizing_full = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    b33 = solve_biasgen_lscaled(1.5, sizing_full, l_scale=0.55)
    b18 = {"v_b_tail": 0.62, "v_b_ncas": 1.05, "v_b_pcas": 0.85, "v_b_pload": 1.15}

    print("\n--- AUDIT 2: Symmetrically-Gated M9+M7/M8 Dynamic OTA + Controller PEX Co-Sim ---")
    ota_res = audit_symmetric_dynamic_ota(b33)
    print(f"{'Mode':<12} {'I_PHI1 (uA)':>12} {'I_BstPk (uA)':>13} {'I_Lin (uA)':>11} {'I_Avg (uA)':>11} {'P_OTA (mW)':>11} {'P_Ctrl (uW)':>12} {'VCMO Glitch':>12}")
    print("-" * 98)
    for m, v in ota_res.items():
        print(f"{m:<12} {v['i_phi1_uA']:>12.2f} {v['i_boost_pk_uA']:>13.2f} {v['i_lin_uA']:>11.2f} {v['i_avg_uA']:>11.2f} {v['p_ota_mW']:>11.4f} {v['p_ctrl_uW']:>12.2f} {v['vcmo_glitch_mV']:>9.1f} mV")

    print("\n--- AUDIT 3: Complete Per-Channel `PDN_CH = 1` Shutdown Leakage Audit (Real Magic C+CC PEX) ---")
    pdn_res = audit_full_channel_pdn(b33, b18)
    print(f"{'Block':<30} {'Count':>6} {'I_3P3 (nA)':>12} {'I_1V8 (nA)':>12} {'P_block (uW)':>14} {'Status':>10}")
    print("-" * 88)
    counts = {
        "ch_pdn_bias_mux (PEX)": 1,
        "dyn_bias_ctrl (PEX)": 1,
        "S1_ota_dyn (PEX)": 0,  # audited separately; S1_full_stage already includes S1 OTA!
        "S1_full_stage (PEX)": 1,
        "S2_full_stage (PEX)": 1,
        "S3_1x_handoff (PEX)": 1,
        "S4..S17_tierC_1v8_1x (PEX)": 14,
        "S18_flash_2b": 1,
        "vref18_buf (PEX, EN=0)": 1,
    }
    tot_i33 = 0.0
    tot_i18 = 0.0
    tot_puw = 0.0
    for blk, v in pdn_res.items():
        cnt = counts[blk]
        st = "PASS" if (abs(v["i33_nA"]) + abs(v["i18_nA"])) < 100.0 else "LEAK!"
        print(f"{blk:<30} {cnt:>6d} {v['i33_nA']:>12.3f} {v['i18_nA']:>12.3f} {v['p_uW']:>14.5f} {st:>10}")
        tot_i33 += cnt * v["i33_nA"]
        tot_i18 += cnt * v["i18_nA"]
        tot_puw += cnt * v["p_uW"]
    print("-" * 88)
    print(f"{'TOTAL 18-STAGE CHANNEL (PDN=1)':<30} {'1 ch':>6} {tot_i33:>12.3f} {tot_i18:>12.3f} {tot_puw:>14.5f} {'PASS' if tot_puw < 5.0 else 'CHECK':>10}")
    print(f"Powerdown Ratio (Active ~9.8 mW / PDN {tot_puw:.4f} uW) = {9800.0 / max(tot_puw, 1e-9):,.0f}x reduction!")

    out_j = SCRATCH / "pdn_and_dyn_audit_results.json"
    out_j.write_text(json.dumps({"one_shot": pw_res, "dyn_ota": ota_res, "pdn_audit": pdn_res, "total_ch_pdn_uW": round(tot_puw, 5)}, indent=2))
    print(f"\nSaved -> {out_j}")


if __name__ == "__main__":
    main()
