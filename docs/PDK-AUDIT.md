# VM102 PDK audit for Hammer integration

Date: 2026-12-10. Host: `vm102-bridge` (192.168.5.202 via Tailscale), CentOS 7,
root. All paths below are on VM102.

## Verdict

VM102 has **one genuinely complete commercial PDK** (TSMC 28HPC+) with all the
digital-backend collateral Hammer needs — Liberty, LEF, QRC techfiles, SRAM/IO
macros. It also has **Cadence IC617** and **Mentor Calibre 2015**.

But a Hammer PDK integration needs three layers at once, and only one and a
half are present:

| Layer | Status on VM102 |
|---|---|
| 1. PDK data | TSMC 28HPC+ complete; NCSU CDK is analog-only; no open PDK data |
| 2. Hammer technology plugin | sky130/asap7/nangate45 plugin **code** ships in hammer-vlsi 1.2.0, but their PDK **data** is absent; no tsmc28 plugin |
| 3. EDA tools | VCS + Verdi (sim) and Calibre (DRC/LVS) present; DC/PT/ICC2/Innovus/Genus absent |

**Conclusion:** you cannot do a full Hammer synthesis/place-and-route flow on
this machine today. You *can* do simulation (already working, see
`EDA-BACKEND.md`) and, with extra wiring, Calibre DRC/LVS.

## What is installed

### TSMC 28HPC+ (`/opt/PDKs/tsmc28hpcplus`, 591 GB dedicated `/dev/vda`)

Digital standard cells — 15 variants under `logic/`, covering
`bwp7t` / `bwp12t` / `bwp40p140` with `hvt` / `lvt` / `cg` / `cghvt` / `cgcw`
thresholds:

```
tcbn28hpcplusbwp7t40p140_180b      tcbn28hpcplusbwp12t40p140_180a
tcbn28hpcplusbwp7t40p140hvt_180a   tcbn28hpcplusbwp12t40p140cg_110c
tcbn28hpcplusbwp7t40p140lvt_180b   ... (15 total)
```

Inside each variant (e.g. `.../tcbn28hpcplusbwp7t40p140_180b/AN61001_20180509/`):

- `TSMCHOME/digital/Front_End/timing_power_noise/CCS/<lib>/..._ccs.lib`
  — CCS Liberty, dozens of PVT corners (`ssg/tt/ffg`, `0p72v/0p8v/0p9v/1v`,
  `-40c/0c/85c/125c`).
- `*.tar/TSMCHOME/digital/Back_End/lef/.../*.lef` — physical LEF.
- `*.tar/.../celtic/.../*.cdb` — Cadence CDB timing views.
- `*_vlg.tar`, `*_gds.tar`, `*_spi.tar`, `*_nldm.tar`, `*_cdk.tar` — Verilog,
  GDS, SPICE, NLDM, Cadence CDK collateral.

Parasitic extraction (`TF/`): 9-corner QRC / Star-RCXT / xCalibre / IRCX /
TLU+ decks for 1p7m–1p10m stackups, e.g.

```
TF/RC_QRC_cln28hpc+_1p10m_5x2y2z_ut-alrdl_9corners_1.3a.tar/
  RC_QRC_..._cbest.tar/qrcTechFile
```

Macros: `Memory/` (SRAM/ROM/register-file generators), `IO/`, `EFUSE/`.
Technology file: `PDK/ipdk_techfile_14a/techfile`.
No `.svrf` DRC/LVS deck was found unpacked — likely still inside
`PDK/tsmc28hpc+.zip` or the `TF/TN28CLBL*.zip` archives.

### NCSU CDK 1.6.0.beta (`/library/NCSU_PDK/ncsu-cdk-1.6.0.beta`)

Academic Cadence kit (2007): Virtuoso techfiles, Spectre/HSPICE device models,
`NCSU_Analog_Parts`, `NCSU_Digital_Parts`, and tech libs
`ami06 / ami16 / hp06 / tsmc02 / tsmc02d / tsmc03 / tsmc03d / tsmc04_4M2P`.
No modern Liberty/LEF/QRC — **not usable for a Hammer digital flow**. Good for
schematic/analog teaching only.

### Hammer 1.2.0 plugins (`/root/eda-venvs/hammer/lib/python3.11/site-packages/hammer/technology/`)

Plugins present: `asap7`, `nangate45`, `sky130`, `nop`. No `tsmc28` — Hammer
core does not ship commercial-tech plugins; those come from NDA vendor repos.

Their required external data is **not** on VM102:

| Plugin | Needs | Present? |
|---|---|---|
| sky130 | `$PDK_ROOT/share/pdk/sky130A` from open_pdks (+ optional NDA `s8/V2.0.1`) | no |
| asap7 | `ASAP7_PDK_CalibreDeck.tar` + `asap7sc7p5t_27` stdcell | no |
| nangate45 | OpenROAD-flow nangate45 PDK | no |

Note VM102 **cannot reach github.com** (PyPI works via mirror), so downloading
open PDK tarballs must be done on the host and transferred in.

### EDA tools

| Tool | Version / path | Use |
|---|---|---|
| VCS | V-2023.12-SP2, `/root/synopsys_apps/vcs/.../bin/vcs` | simulate — working |
| Verdi | V-2023.12-SP2, `/root/synopsys_apps/verdi/.../bin/verdi` | waveform — working |
| Calibre | 2015.2, `/opt/mentor/Calibre2015/aoi_cal_2015.2_36.27/pkgs/icv.aoi/bin/calibre` | DRC/LVS (untested) |
| Cadence IC617 | `/opt/cadence/IC617` | schematic/analog front-end |
| DC / PT / Formality / ICC / ICC2 | absent | synthesis / STA / formal / PR |
| Genus / Innovus / Encounter | absent | synthesis / PR |

## Environment landmine

`TSMC_CAL_DFM_PATH=/opt/PDKs/tsmc/CRNxxG/Calibre/lvs/DFM` points to a path
that **does not exist** — an inherited/stale variable. The real PDK is under
`/opt/PDKs/tsmc28hpcplus`. Do not trust that env var for tool wiring.

## Integration options (with trade-offs)

| Option | What it gives | Cost / blocker |
|---|---|---|
| **A. Keep simulation-only** (current state) | RTL sim + FSDB waveform via `gh sim` / `gh wave` | No synthesis/P&R. Already done. |
| **B. Build a `tsmc28` tech plugin** (custom `HammerTechnology`, mapping the 15 cell libs, 9-corner QRC, stackups into Hammer config) | Unlocks Hammer synthesis/PR config generation for the real PDK | Still needs DC/Innovus binaries + license, which VM102 lacks. Also needs NDA to be respected — this is a commercial PDK. |
| **C. Bring in an open PDK** (sky130A or asap7 tarball from host) | Works with Hammer's built-in plugin code; well-trodden path | Data must be fetched on host (GitHub blocked on VM102): sky130A ~1 GB, asap7 ~hundreds of MB. Still needs a synthesizer/PR tool — could pair with open-source yosys/OpenROAD if installed. |
| **D. Calibre DRC/LVS only** | Verify layouts against TSMC28 decks | Needs DRC/LVS decks unpacked from the zips; standalone, not a Hammer activity yet. |

Recommendation: **A → C → B**. Continue using the working simulation path;
if you want a real end-to-end Hammer PR experiment, option C with OpenROAD is
the only route with no tool-license blocker. Option B is only worth the effort
once a synthesizer/P&R tool with license lands on VM102.

## Choosing the open PDK: Sky130

Official Hammer docs (`https://hammer-vlsi.readthedocs.io/en/stable/`) list
exactly three open technologies. Comparing them for "most general":

| PDK | Node | Tool support in Hammer | NDA needed? | Data size | Verdict |
|---|---|---|---|---|---|
| **sky130** | 130 nm | OpenROAD **full RTL→GDS** (syn/par/drc/lvs) + commercial (VCS/Innovus/Genus/Calibre) | **No** for open flow; only Calibre signoff DRC/LVS needs NDA s8 | ~42 GB incl. tools | **most general** |
| asap7 | 7 nm | Commercial flow; Calibre decks only support 2015-era Calibre; needs gdstk/gdspy 4x scaling | no | moderate | research-only; many known DRC/LVS issues |
| nangate45 | 45 nm | "Only OpenROAD-flow tools are supported, but compatibility ... is no longer maintained" | no | small | too narrow, unmaintained |

Evidence that sky130 is the general choice:

- Hammer ships an official end-to-end tutorial — `Examples/openroad-sky130.html`
  runs `pass` design through `syn`, `par`, `drc`, `lvs` entirely with open tools:
  `make design=pass pdk=sky130 tools=or env=my <step>`.
- The Sky130 doc explicitly says the NDA PDK is "**NOT REQUIRED** for the
  remaining commercial flow, as well as the open-source tool flow."
- It is the only one with both an open-source and a commercial flow documented;
  the other two are each restricted to one backend.
- Largest community/resources (SkyWater Slack 80+ channels, sram22/OpenRAM
  macros, efabless MPW/ChipIgnite path).

### Practical setup on VM102

Install via `e2e/scripts/setup-sky130-openroad.sh` from a Hammer source clone.
It installs OpenROAD via conda and builds sky130A via `open_pdks` from
`google/skywater-pdk`; total ~42 GB. Hammer YAML key:
`technology.sky130.sky130A: "<PREFIX>/share/pdk/sky130A"`.

Two VM102-specific constraints:

1. GitHub is unreachable from VM102 — clone the repos on the Windows host and
   transfer in, or mirror through a proxy.
2. Skip NDA (unavailable anyway). Run DRC/LVS with the open magic/netgen path,
   not Calibre — Calibre signoff for sky130 needs the NDA `s8/V2.0.1` deck.
   The VCS/Verdi simulation chain already works and applies unchanged.
