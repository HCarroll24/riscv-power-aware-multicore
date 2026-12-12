"""
**************************************************************************
 File:      run_power_matrix.py
 Project:   RISC-V Power Aware
 Author:    carrollh@msoe.edu <Hunter C>
 Date:      11 December 2026
 Provides:
    Single-core power matrix, run on the tagged commit
    "single-core-power-optimized" (09df414). Every power benchmark on
    every register-file / isolation configuration, through the Quartus
    Power Analyzer, with the results collected into CSV files.

    Configs (one Quartus revision each, so each keeps its own fit):
        ff_none     flip-flop register file, no isolation         (H1 reference)
        m20k_none   M20K register file,      no isolation         (H1 / H2 baseline)
        m20k_sh     M20K register file,      shifter isolation    (H2)
        m20k_br     M20K register file,      comparator isolation (H2)

    The flip-flop register file is your own, taken read-only from git
    history: rtl/core/regfile.vhd as it was just before commit da3ce1f
    ("Updated regfile to ram block"). It has the same ports.

    The script never edits tracked source files. It writes per-config
    copies of multicorecpu.vhd (isolation generics set in the
    SINGLE_CORE instance) and the flip-flop regfile into
    power_matrix/src/, and points each Quartus revision at those copies.

    For each config (and seed):
      1. create quartus/pm_<config>_s<seed>.qsf and compile it once
      2. check the fit really has / lacks the hold registers and the
         M20K register file (stops if not)
      3. for each program:
           a. copy programs/power/<prog>.mif to benchmarks/irom.mif
           b. RTL sim: window start/end and checksum
           c. update_mif + EDA netlist (ROM changes, fit does not)
           d. gate-level sim, every node dumped to a VCD
           e. Power Analyzer over the window, report saved

 Outputs (all under power_matrix/):
    results/summary.csv      one row per config, program, seed
    results/hierarchy.csv    every hierarchy row of every report
    results/resources.csv    ALMs, registers, RAM blocks, Fmax per build
    results/comparison.txt   H1 and H2 changes in core power
    reports/<config>_s<seed>/<prog>.pow.rpt  (+ .json run info)
    vcd/<config>_s<seed>/<prog>.vcd
    logs/                    every Quartus and Questa log

 Changes it makes outside power_matrix/ (undone at the end):
    benchmarks/irom.mif        overwritten per program, restored
    quartus/multicorecpu.qpf   revisions added, restored
 Files it adds outside power_matrix/ (git ignores most of them):
    quartus/pm_*.qsf, quartus/output_files/pm_*, quartus/qdb,
    quartus/simulation/questa/pm_*, sim/work, sim/_pm_*.do

 Usage (from the repo root, Git Bash or cmd, on the results branch):
    python programs/scripts/run_power_matrix.py
    python programs/scripts/run_power_matrix.py --configs m20k_none,m20k_sh --programs power_alu
    python programs/scripts/run_power_matrix.py --seeds 1,2,3,4,5
    python programs/scripts/run_power_matrix.py --resume
    python programs/scripts/run_power_matrix.py --summarize-only

 Needs:
    git, quartus_sh, quartus_cdb, quartus_eda, quartus_pow and vsim on
    PATH, or the default install under C:/altera_pro/25.1. Python 3.8+,
    no extra packages.
**************************************************************************
"""

import argparse
import csv
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


# ----------------------------------------------------------------------
# Project layout (as of tag single-core-power-optimized)
# ----------------------------------------------------------------------
def find_root():
    """Walk up from this script to the repo root (the folder with quartus/, sim/, rtl/)."""
    here = Path(__file__).resolve().parent
    for folder in [here] + list(here.parents):
        if (folder / "quartus").is_dir() and (folder / "sim").is_dir() and (folder / "rtl").is_dir():
            return folder
    sys.exit("error: cannot find the repo root (quartus/, sim/, rtl/) above " + str(here))


ROOT = find_root()
QUARTUS_DIR = ROOT / "quartus"
SIM_DIR = ROOT / "sim"
RTL_DIR = ROOT / "rtl"
NETLIST_DIR = QUARTUS_DIR / "simulation" / "questa"
OUTPUT_FILES = QUARTUS_DIR / "output_files"
IROM_MIF = ROOT / "benchmarks" / "irom.mif"
PROG_DIR = ROOT / "programs" / "power"
COMPILE_DO = SIM_DIR / "compile.do"

WORK = ROOT / "power_matrix"
SRC_DIR = WORK / "src"
VCD_DIR = WORK / "vcd"
REPORT_DIR = WORK / "reports"
RESULT_DIR = WORK / "results"
LOG_DIR = WORK / "logs"
BACKUP_DIR = WORK / "backup"

PROJECT = "multicorecpu"
MAIN_QSF = QUARTUS_DIR / (PROJECT + ".qsf")
QPF = QUARTUS_DIR / (PROJECT + ".qpf")
TOP_VHD = RTL_DIR / "fpga" / "multicorecpu.vhd"
REGFILE_VHD = RTL_DIR / "core" / "regfile.vhd"

# the commit this script was written for, and where the flip-flop
# register file lives in history
EXPECTED_TAG = "single-core-power-optimized"
FF_REGFILE_REV = "da3ce1f~1"     # last commit before "Updated regfile to ram block"

# name: (register file, SH_ISOLATE, BR_COMP_ISOLATE)
CONFIGS = {
    "ff_none":   ("ff",   False, False),
    "m20k_none": ("m20k", False, False),
    "m20k_sh":   ("m20k", True,  False),
    "m20k_br":   ("m20k", False, True),
}

PROGRAMS = ["power_spin", "power_alu", "power_mem", "power_branch", "power_chase"]

CORE = "SINGLE_CORE"     # core instance in multicorecpu.vhd; the IROM is inside it

# default install, used when a tool is not on PATH
QUARTUS_BIN = Path("C:/altera_pro/25.1/quartus/bin64")
QUESTA_BIN = Path("C:/altera_pro/25.1/questa_fse/win64")
QUESTA_INTEL = "C:/altera_pro/25.1/questa_fse/intel"

CLOCK_NS = 20               # 50 MHz, same as the SDC and the testbench
RTL_RUN_CAP = "10 ms"       # RTL sim gives up after this
GATE_MARGIN_NS = 1000       # gate sim runs this far past WINDOW END
ROUNDED_ROW_ERROR_MW = 0.5  # rows printed as 0.001 W are rounded to 1 mW

# lines of the main qsf that each revision replaces or drops
STRIP_FROM_REVISION = re.compile(
    r"POWER_INPUT_FILE_NAME|POWER_VCD_FILE_START_TIME|POWER_VCD_FILE_END_TIME|"
    r"POWER_READ_INPUT_FILE|POWER_OUTPUT_SAF_NAME|"
    r"name SEED\b|set_parameter -name (SH_ISOLATE|BR_COMP_ISOLATE)|"
    r"sim/tb_multicorecpu\.vhd|rtl/fpga/multicorecpu\.vhd|rtl/core/regfile\.vhd")
POWER_INPUT_LINE = re.compile(
    r"POWER_INPUT_FILE_NAME|POWER_VCD_FILE_START_TIME|POWER_VCD_FILE_END_TIME|POWER_READ_INPUT_FILE")


# ----------------------------------------------------------------------
# Generated testbench: same markers as sim/tb_multicorecpu.vhd, plus the
# time CORE_EN goes high, used to line the RTL window up with the gate sim
# ----------------------------------------------------------------------
TB_VHD = """\
-- Generated by run_power_matrix.py: power-window testbench (single core).
library ieee;
use ieee.std_logic_1164.all;

entity TB_POWER is
end entity TB_POWER;

architecture SIM of TB_POWER is
	signal CLK	:	std_logic							:=	'0';
	signal KEY	:	std_logic_vector(3 downto 0)	:=	"1111";	-- no button pressed
	signal SW	:	std_logic_vector(9 downto 0)	:=	(others => '0');
	signal LEDR	:	std_logic_vector(9 downto 0);
	signal HEX0, HEX1, HEX2, HEX3, HEX4, HEX5	:	std_logic_vector(6 downto 0);
begin
	CLK	<=	not CLK after 10 ns;	-- 50 MHz

	DUT	:	entity work.MULTICORECPU
		port map(
			CLK	=>	CLK,
			KEY	=>	KEY,
			SW		=>	SW,
			LEDR	=>	LEDR,
			HEX0	=>	HEX0,
			HEX1	=>	HEX1,
			HEX2	=>	HEX2,
			HEX3	=>	HEX3,
			HEX4	=>	HEX4,
			HEX5	=>	HEX5);

	CORE_EN_RISE	:	process
		alias CEN	is <<signal .TB_POWER.DUT.CORE_EN	:	std_logic>>;
	begin
		wait until CEN = '1';
		report "CORE_EN HIGH " & time'image(now);
		wait;
	end process CORE_EN_RISE;

	WINDOW	:	process
		alias ADDR	is <<signal .TB_POWER.DUT.DBUS_ADDR	:	std_logic_vector(31 downto 0)>>;
		alias WDATA	is <<signal .TB_POWER.DUT.DBUS_WDATA	:	std_logic_vector(31 downto 0)>>;
		alias WE		is <<signal .TB_POWER.DUT.DBUS_WE		:	std_logic>>;
	begin
		wait until rising_edge(CLK) and WE = '1' and ADDR = x"FF2000F0" and WDATA = x"00000001";
		report "WINDOW START " & time'image(now);
		wait until rising_edge(CLK) and WE = '1' and ADDR = x"FF2000F4";
		report "CHECKSUM " & to_hstring(WDATA);
		wait until rising_edge(CLK) and WE = '1' and ADDR = x"FF2000F0" and WDATA = x"00000002";
		report "WINDOW END " & time'image(now);
		wait for 100 ns;
		std.env.stop;
		wait;
	end process WINDOW;
end architecture SIM;
"""


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def find_tool(name, fallback_dir):
    """Return the full path of a tool: PATH first, then the install dir."""
    found = shutil.which(name)
    if found:
        return found
    if fallback_dir is not None:
        for candidate in (fallback_dir / (name + ".exe"), fallback_dir / name):
            if candidate.exists():
                return str(candidate)
    sys.exit("error: cannot find " + name + " (add it to PATH)")


def run(cmd, cwd, log_name):
    """Run a command, save its output to a log, stop the script on failure."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / log_name
    print("    $ " + " ".join(str(c) for c in cmd))
    start = time.time()
    result = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            errors="replace")
    log_path.write_text(result.stdout, encoding="utf-8", errors="replace")
    print("      done in %.0f s, log: %s" % (time.time() - start, log_path.name))
    if result.returncode != 0:
        sys.exit("error: command failed, see " + str(log_path))
    return result.stdout


def git(*args):
    """Run a read-only git command in the repo and return its output."""
    try:
        result = subprocess.run(["git"] + list(args), cwd=ROOT, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, errors="replace")
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def to_ns(value, unit):
    """Convert a VHDL time'image or VCD time to nanoseconds."""
    scale = {"fs": 1e-6, "ps": 1e-3, "ns": 1.0, "us": 1e3, "ms": 1e6, "s": 1e9}
    return float(value) * scale[unit]


def revision_name(config, seed):
    return "pm_" + config + "_s" + str(seed)


def run_tag(config, seed):
    return config + "_s" + str(seed)


def write_if_changed(path, text):
    """Write a file only when its contents change (keeps Quartus from recompiling)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text() == text:
        return
    path.write_text(text)


def rel_to_quartus(path):
    """A path as Quartus wants it in a qsf: relative to quartus/, forward slashes."""
    return Path("..").joinpath(path.relative_to(ROOT)).as_posix()


# ----------------------------------------------------------------------
# Safety checks and provenance
# ----------------------------------------------------------------------
def check_checkout():
    """Stop unless the folder holds the single-core commit this script expects."""
    missing = []
    for needed in (IROM_MIF, COMPILE_DO, TOP_VHD, REGFILE_VHD, PROG_DIR):
        if not needed.exists():
            missing.append(str(needed.relative_to(ROOT)))
    top = ""
    if TOP_VHD.exists():
        top = TOP_VHD.read_text(errors="replace")
    if missing or "SINGLE_CORE" not in top:
        sys.exit("error: this folder is not on the single-core commit.\n"
                 "  Switch to the results branch first:\n"
                 "    git switch power-results\n"
                 "  (missing: " + ", ".join(missing) + ")")

    head = git("rev-parse", "HEAD")
    if head is None:
        print("warning: git not available; cannot record which commit produced the results")
        return {"commit": "unknown", "uncommitted_changes": "unknown"}
    head = head.strip()
    tagged = git("rev-list", "-n", "1", EXPECTED_TAG)
    if tagged is not None and head != tagged.strip():
        print("note: HEAD is " + head[:7] + ", tag " + EXPECTED_TAG + " is " + tagged.strip()[:7] +
              ". Fine if the only new commit is this script.")

    # tracked source files that differ from HEAD would silently change the results
    changed = git("status", "--porcelain", "--untracked-files=no", "--", "rtl", "quartus",
                  "sim", "programs", "benchmarks")
    dirty = []
    if changed:
        for line in changed.splitlines():
            if line.strip():
                dirty.append(line.strip())
    if dirty:
        print("warning: tracked files differ from the commit; results will not match it exactly:")
        for line in dirty[:10]:
            print("    " + line)
    return {"commit": head, "uncommitted_changes": len(dirty)}


# ----------------------------------------------------------------------
# Backups of the files the script changes
# ----------------------------------------------------------------------
def backup_targets():
    return [QPF, IROM_MIF]


def restore_backups(quiet=False):
    """Put back every file this script changed. Safe to call twice."""
    restored = False
    for target in backup_targets():
        saved = BACKUP_DIR / target.name
        if saved.exists():
            shutil.copyfile(saved, target)
            saved.unlink()
            restored = True
    if restored and not quiet:
        print("restored " + ", ".join(t.name for t in backup_targets()))
    return restored


def make_backups():
    """Save the files this script changes. A leftover backup means a crashed run."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    if restore_backups(quiet=True):
        print("note: found backups from an interrupted run and restored them first")
    for target in backup_targets():
        shutil.copyfile(target, BACKUP_DIR / target.name)


# ----------------------------------------------------------------------
# Per-config sources and Quartus revisions
# ----------------------------------------------------------------------
def make_sources(configs, ff_regfile):
    """Write the per-config top level, the flip-flop regfile and the testbench."""
    top_text = TOP_VHD.read_text()
    for config in configs:
        rf, sh, br = CONFIGS[config]
        text, n_sh = re.subn(r"(SH_ISOLATE\s*=>\s*)\w+", r"\g<1>" + str(sh).lower(), top_text)
        text, n_br = re.subn(r"(BR_COMP_ISOLATE\s*=>\s*)\w+", r"\g<1>" + str(br).lower(), text)
        if n_sh != 1 or n_br != 1:
            sys.exit("error: expected one SH_ISOLATE and one BR_COMP_ISOLATE generic map in "
                     + TOP_VHD.name + ", found %d and %d" % (n_sh, n_br))
        header = "-- Generated by run_power_matrix.py from rtl/fpga/multicorecpu.vhd\n" \
                 "-- config " + config + ": SH_ISOLATE=" + str(sh).lower() + \
                 ", BR_COMP_ISOLATE=" + str(br).lower() + "\n"
        write_if_changed(SRC_DIR / config / "multicorecpu.vhd", header + text)

    if ff_regfile is not None:
        ff_text = Path(ff_regfile).read_text()
        source = ff_regfile
    else:
        ff_text = git("show", FF_REGFILE_REV + ":rtl/core/regfile.vhd")
        source = "git " + FF_REGFILE_REV + ":rtl/core/regfile.vhd"
        if ff_text is None:
            sys.exit("error: cannot read the flip-flop regfile from git history (" + FF_REGFILE_REV +
                     "). Pass it with --ff-regfile <file>.")
    if re.search(r'ramstyle[^;]*"M20K"', ff_text, re.IGNORECASE):
        sys.exit("error: the flip-flop regfile from " + source + " is an M20K design")
    if "USE_A1" not in ff_text:
        sys.exit("error: the flip-flop regfile from " + source + " lacks the USE_A1/USE_A2 ports")
    write_if_changed(SRC_DIR / "regfile_ff.vhd",
                     "-- Taken by run_power_matrix.py from " + source + "\n" + ff_text)
    write_if_changed(SRC_DIR / "tb_power.vhd", TB_VHD)


def regfile_path(config):
    if CONFIGS[config][0] == "ff":
        return SRC_DIR / "regfile_ff.vhd"
    return REGFILE_VHD


def make_revisions(configs, seeds):
    """Create quartus/pm_<config>_s<seed>.qsf and add them to the qpf."""
    main_lines = MAIN_QSF.read_text().splitlines()
    names = []
    for config in configs:
        rf, sh, br = CONFIGS[config]
        for seed in seeds:
            rev = revision_name(config, seed)
            names.append(rev)
            lines = []
            for line in main_lines:
                if not STRIP_FROM_REVISION.search(line):
                    lines.append(line)
            lines.append("")
            lines.append("# ---- run_power_matrix.py: config " + config + ", seed " + str(seed))
            lines.append("set_global_assignment -name VHDL_FILE " +
                         rel_to_quartus(SRC_DIR / config / "multicorecpu.vhd"))
            lines.append("set_global_assignment -name VHDL_FILE " +
                         rel_to_quartus(regfile_path(config)))
            lines.append("set_parameter -name SH_ISOLATE " + str(sh).lower())
            lines.append("set_parameter -name BR_COMP_ISOLATE " + str(br).lower())
            lines.append("set_global_assignment -name SEED " + str(seed))
            lines.append("set_global_assignment -name POWER_OUTPUT_SAF_NAME " + rev + ".saf")
            write_if_changed(QUARTUS_DIR / (rev + ".qsf"), "\n".join(lines) + "\n")

    qpf_lines = QPF.read_text().splitlines()
    for rev in names:
        entry = 'PROJECT_REVISION = "' + rev + '"'
        if entry not in qpf_lines:
            qpf_lines.append(entry)
    QPF.write_text("\n".join(qpf_lines) + "\n")


def set_power_input(rev, vcd, start_ns, end_ns):
    """Point a revision's Power Analyzer at one VCD and window."""
    qsf = QUARTUS_DIR / (rev + ".qsf")
    lines = []
    for line in qsf.read_text().splitlines():
        if not POWER_INPUT_LINE.search(line):
            lines.append(line)
    section = vcd.name
    lines.append("set_global_assignment -name POWER_INPUT_FILE_NAME " + rel_to_quartus(vcd) +
                 " -entity multicorecpu -section_id " + section)
    lines.append('set_global_assignment -name POWER_VCD_FILE_START_TIME "%d ns" '
                 "-entity multicorecpu -section_id %s" % (start_ns, section))
    lines.append('set_global_assignment -name POWER_VCD_FILE_END_TIME "%d ns" '
                 "-entity multicorecpu -section_id %s" % (end_ns, section))
    lines.append("set_instance_assignment -name POWER_READ_INPUT_FILE " + section +
                 " -to MULTICORECPU -entity multicorecpu")
    qsf.write_text("\n".join(lines) + "\n")


def find_netlist(rev):
    """The EDA netlist and VCD node script Quartus wrote for a revision."""
    vo = NETLIST_DIR / (rev + ".vo")
    tcl = NETLIST_DIR / (rev + "_dump_all_vcd_nodes.tcl")
    if not vo.exists() or not tcl.exists():
        sys.exit("error: no gate netlist for " + rev + " in " + str(NETLIST_DIR) +
                 " (check the EDA Netlist Writer settings)")
    return vo, tcl


def check_netlist(config, rev, tcl):
    """Stop if the fitted design does not match the config (the old pw_none mistake)."""
    rf, sh, br = CONFIGS[config]
    problems = []

    # hold registers: by name in the gate netlist's node list
    text = tcl.read_text(errors="replace")
    for label, name, wanted in [("shifter hold registers", "IDEX_SH_A", sh),
                                ("comparator hold registers", "IDEX_BR_A", br)]:
        has = re.search(re.escape(CORE) + r"\|(?:[A-Za-z0-9_]+\.)?" + name, text) is not None
        if has and not wanted:
            problems.append("the fit has " + label + " (" + name + ") but " + config + " should not")
        if wanted and not has:
            problems.append("the fit has no " + label + " (" + name + ") but " + config + " needs them")

    # register file: from the Fitter RAM Summary (M20K vs flip-flops)
    fit = OUTPUT_FILES / (rev + ".fit.rpt")
    if not fit.exists():
        problems.append("no fitter report " + fit.name + " to check the register file")
    else:
        fit_text = fit.read_text(errors="replace")
        m20k = len(re.findall(re.escape(CORE) + r"\|[^;]*REG_FILE\|RAM[12]_rtl_\d+[^;]*;\s*M20K\s*;",
                              fit_text))
        mlab = len(re.findall(re.escape(CORE) + r"\|[^;]*REG_FILE\|[^;]*;\s*MLAB\s*;", fit_text))
        if rf == "m20k" and m20k < 2:
            problems.append("the register file is not two M20K blocks (found %d)" % m20k)
        if rf == "ff" and (m20k > 0 or mlab > 0):
            problems.append("the register file was put in RAM, not flip-flops")
    if problems:
        sys.exit("error: " + rev + " does not match config " + config + ":\n  " +
                 "\n  ".join(problems))
    print("      fit check OK (shifter hold %s, comparator hold %s, regfile %s)" % (sh, br, rf))


def rom_hash(vo_path):
    """Hash every mem_init string in the netlist (changes when the ROM does)."""
    text = vo_path.read_text(errors="replace")
    inits = re.findall(r'\.mem_init\d+\s*\(\s*"([^"]*)"', text)
    return hashlib.sha1("".join(inits).encode()).hexdigest()


# ----------------------------------------------------------------------
# Questa
# ----------------------------------------------------------------------
def rtl_do_lines(config):
    """sim/compile.do, with this config's regfile, top level and testbench."""
    compile_lines = []
    vsim_line = None
    rf_sim = Path(regfile_path(config)).as_posix()
    top_sim = (SRC_DIR / config / "multicorecpu.vhd").as_posix()
    tb_sim = (SRC_DIR / "tb_power.vhd").as_posix()
    for line in COMPILE_DO.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("vsim "):
            vsim_line = stripped.replace("work.tb_multicorecpu", "work.tb_power")
            continue
        if stripped.startswith("vcom") and "tb_multicorecpu.vhd" in stripped:
            line = "vcom -2008 " + tb_sim
        line = line.replace("../rtl/core/regfile.vhd", rf_sim)
        line = line.replace("../rtl/fpga/multicorecpu.vhd", top_sim)
        compile_lines.append(line)
    if vsim_line is None or "work.tb_power" not in vsim_line:
        sys.exit("error: could not find the vsim line for tb_multicorecpu in " + str(COMPILE_DO))
    return compile_lines, vsim_line


def compile_rtl(vsim, config):
    """Compile this config's RTL and the testbench into sim/work."""
    compile_lines, vsim_line = rtl_do_lines(config)
    do_file = SIM_DIR / "_pm_rtl_compile.do"
    do_file.write_text("\n".join(compile_lines + ["quit -f"]) + "\n")
    run([vsim, "-c", "-do", do_file.name], SIM_DIR, "rtl_compile_" + config + ".log")
    return vsim_line


def parse_rtl(transcript):
    """Pull CORE_EN, the window and the checksum out of a Questa transcript."""
    time_re = r"\s+([\d.]+)\s*(fs|ps|ns|us|ms)"
    core_en = re.search(r"CORE_EN HIGH" + time_re, transcript)
    start = re.search(r"WINDOW START" + time_re, transcript)
    end = re.search(r"WINDOW END" + time_re, transcript)
    checksum = re.search(r"CHECKSUM\s+([0-9A-Fa-f]{8})", transcript)
    if core_en is None or start is None or end is None or checksum is None:
        return None
    return {
        "core_en_ns": to_ns(core_en.group(1), core_en.group(2)),
        "start_ns": to_ns(start.group(1), start.group(2)),
        "end_ns": to_ns(end.group(1), end.group(2)),
        "checksum": checksum.group(1).upper(),
    }


def rtl_window(vsim, vsim_line, config, prog):
    """RTL sim of the compiled config with this program in the ROM."""
    lines = [vsim_line, "run " + RTL_RUN_CAP, "quit -f"]
    do_file = SIM_DIR / "_pm_rtl_window.do"
    do_file.write_text("\n".join(lines) + "\n")
    out = run([vsim, "-c", "-do", do_file.name], SIM_DIR, "rtl_" + config + "_" + prog + ".log")
    found = parse_rtl(out)
    if found is None:
        sys.exit("error: no CORE_EN / WINDOW START / CHECKSUM / WINDOW END for " + prog +
                 ". Check the log; the checksum (0xFF2000F4) must be written before the"
                 " end marker (0xFF2000F0 = 2).")
    return found


def gate_vcd(vsim, config, seed, prog, vo, tcl, run_ns):
    """Gate-level sim of the netlist, every node dumped to a VCD (runs in power_matrix/)."""
    rev = revision_name(config, seed)
    lib = "gate_" + rev
    lines = [
        "vlib " + lib,
        "vmap " + lib + " " + lib,
        "vmap tennm " + QUESTA_INTEL + "/verilog/tennm",
        "vmap altera_lnsim " + QUESTA_INTEL + "/verilog/altera_lnsim",
        "vmap altera_ver " + QUESTA_INTEL + "/verilog/altera",
        "vlog -work " + lib + " " + vo.as_posix(),
        "vsim -t ps -voptargs=+acc -L tennm -L altera_lnsim -L altera_ver " +
        lib + ".MULTICORECPU",
        "force -freeze CLK 0 0, 1 10ns -repeat 20ns",
        "force -freeze KEY 1111",
        "force -freeze SW 0000000000",
        "source " + tcl.as_posix(),
        "run %d ns" % run_ns,
        "vcd flush",
        "quit -sim",
        "quit -f",
    ]
    do_file = WORK / "_gate_vcd.do"
    do_file.write_text("\n".join(lines) + "\n")

    written = WORK / (rev + ".vcd")     # the node script names the VCD after the revision
    if written.exists():
        written.unlink()
    run([vsim, "-c", "-do", do_file.name], WORK,
        "gate_" + run_tag(config, seed) + "_" + prog + ".log")
    if not written.exists():
        sys.exit("error: gate sim did not write " + str(written))

    dest = VCD_DIR / run_tag(config, seed) / (prog + ".vcd")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    shutil.move(str(written), str(dest))
    return dest


def vcd_first_rise(vcd_path, name_suffix):
    """Time (ns) at which the VCD signal whose name ends with name_suffix first goes to 1."""
    ident = None
    with open(vcd_path, "r", errors="replace") as f:
        header = []
        for line in f:
            header.append(line)
            if "$enddefinitions" in line:
                break
        head = "".join(header)
        ts = re.search(r"\$timescale\s+(\d+)\s*(fs|ps|ns|us|ms|s)\s+\$end", head)
        if ts is None:
            return None
        scale_ns = to_ns(ts.group(1), ts.group(2))
        for var in re.finditer(r"\$var\s+\S+\s+1\s+(\S+)\s+(.+?)\s+\$end", head):
            ref = var.group(2).replace("\\", "").strip()
            if ref.endswith(name_suffix):
                ident = var.group(1)
                break
        if ident is None:
            return None
        now = 0
        for line in f:
            if line.startswith("#"):
                now = int(line[1:].strip() or 0)
            elif line.strip() == "1" + ident:
                return now * scale_ns
    return None


# ----------------------------------------------------------------------
# Report parsing
# ----------------------------------------------------------------------
def parse_watts(text):
    """Return (watts, rounded). Values printed as 0.xxx are rounded to 1 mW."""
    text = text.strip()
    if text == "":
        return None, False
    value = float(text)
    rounded = ("E" not in text.upper()) and value != 0.0
    return value, rounded


def parse_pow_report(path):
    """Summary numbers, block-type table and hierarchy rows of a .pow.rpt."""
    lines = path.read_text(errors="replace").splitlines()
    summary = {}
    for line in lines:
        m = re.match(r";\s*(Total Dynamic Power Dissipation|Total Static Power Dissipation "
                     r"\(Before Savings\)|Total On-Chip Power Dissipation|Power Estimation "
                     r"Confidence)\s*;\s*([^;]+?)\s*;", line)
        if m and m.group(1) not in summary:
            summary[m.group(1)] = m.group(2)

    def table(title):
        start = None
        for i, line in enumerate(lines):
            if line.startswith("; " + title):
                start = i
                break
        if start is None:
            return []
        rows = []
        seps = 0
        for line in lines[start + 1:]:
            if line.startswith("+"):
                seps += 1
                if seps == 3:
                    break
                continue
            if seps == 2 and line.startswith(";"):
                rows.append([c.strip() for c in line.strip().strip(";").split(";")])
        return rows

    blocks = {}
    for row in table("On-Chip Power Dissipation by Block Type"):
        if len(row) >= 4:
            blocks[row[0]] = {"total": parse_watts(row[1])[0],
                              "dynamic": parse_watts(row[2])[0],
                              "static": parse_watts(row[3])[0]}

    hierarchy = []
    for row in table("On-Chip Power Dissipation by Hierarchy"):
        if len(row) < 4:
            continue
        cum, cum_rounded = parse_watts(row[1])
        cur, cur_rounded = parse_watts(row[2])
        entity = ""
        if len(row) > 4:
            entity = row[4]
        hierarchy.append({
            "node": row[0].lstrip("| ").strip(),
            "full_name": row[3],
            "entity": entity,
            "cumulative_w": cum,
            "current_w": cur,
            "current_rounded": cur_rounded,
            "cumulative_rounded": cum_rounded,
        })
    return summary, blocks, hierarchy


def watts_value(text):
    m = re.match(r"([-\d.Ee+]+)\s*W", text or "")
    if m:
        return float(m.group(1))
    return None


def instance_sum(hierarchy, instance):
    """Current-level dynamic power of every node at or below an instance, and how many were rounded."""
    total = 0.0
    rounded = 0
    for row in hierarchy:
        name = row["full_name"]
        if name == instance or name.startswith(instance + "|"):
            if row["current_w"] is not None:
                total += row["current_w"]
                if row["current_rounded"]:
                    rounded += 1
    return total, rounded


def block_cumulative(hierarchy, instance, names):
    """Cumulative power of nodes under instance whose last name part is one of names."""
    total = 0.0
    found = False
    for row in hierarchy:
        full = row["full_name"]
        if not full.startswith(instance + "|"):
            continue
        last = full.split("|")[-1].split(".")[-1]     # generate labels show up as GEN.NAME
        if last in names:
            total += row["cumulative_w"] or 0.0
            found = True
    if found:
        return total
    return None


def core_metrics(hierarchy):
    """Core power (same definition as before: everything under SINGLE_CORE, ROM included), in mW."""
    core_w, rounded = instance_sum(hierarchy, CORE)
    out = {
        "core_mw": core_w * 1e3,
        "core_rounded_rows": rounded,
        "core_rounding_error_mw": ROUNDED_ROW_ERROR_MW * rounded,
    }
    blocks = {
        "irom": ["IROM"],
        "regfile": ["REG_FILE"],
        "alu": ["ALU"],
        "br_comp": ["BR_COMP"],
        "sh_hold": ["IDEX_SH_A", "IDEX_SH_B"],
        "br_hold": ["IDEX_BR_A", "IDEX_BR_B", "IDEX_BR_FUNCT3"],
        "ifid_instr": ["IFID_INSTR"],
    }
    for label, names in blocks.items():
        value = block_cumulative(hierarchy, CORE, names)
        if value is None:
            out[label + "_mw"] = ""
        else:
            out[label + "_mw"] = value * 1e3
    if out["irom_mw"] != "":
        out["core_without_irom_mw"] = out["core_mw"] - out["irom_mw"]
    return out


def parse_resources(rev):
    """ALMs, registers, RAM blocks from the fit summary; slack and Fmax from timing."""
    res = {"revision": rev}
    fit = OUTPUT_FILES / (rev + ".fit.summary")
    if fit.exists():
        text = fit.read_text(errors="replace")
        for key, pattern in [("alms", r"Logic utilization \(in ALMs\)\s*:\s*([\d,]+)"),
                             ("registers", r"Total dedicated logic registers\s*:\s*([\d,]+)"),
                             ("ram_blocks", r"Total RAM Blocks\s*:\s*([\d,]+)"),
                             ("block_memory_bits", r"Total block memory bits\s*:\s*([\d,]+)")]:
            m = re.search(pattern, text)
            if m:
                res[key] = int(m.group(1).replace(",", ""))
    sta = OUTPUT_FILES / (rev + ".sta.summary")
    if sta.exists():
        m = re.search(r"Type\s*:\s*Setup[^\n]*\nSlack\s*:\s*([-\d.]+)", sta.read_text(errors="replace"))
        if m:
            res["setup_slack_ns"] = float(m.group(1))
    sta_rpt = OUTPUT_FILES / (rev + ".sta.rpt")
    if sta_rpt.exists():
        text = sta_rpt.read_text(errors="replace")
        idx = text.find("Fmax Summary")
        if idx >= 0:
            m = re.search(r";\s*([\d.]+)\s*MHz\s*;\s*([\d.]+)\s*MHz", text[idx:idx + 4000])
            if m:
                res["fmax_mhz"] = float(m.group(1))
                res["restricted_fmax_mhz"] = float(m.group(2))
    return res


# ----------------------------------------------------------------------
# One full run of one program on one fitted revision
# ----------------------------------------------------------------------
def run_program(tools, vsim_line, config, seed, prog, index, last_hash, args, provenance):
    rev = revision_name(config, seed)
    tag = run_tag(config, seed)
    report_dest = REPORT_DIR / tag / (prog + ".pow.rpt")
    info_dest = REPORT_DIR / tag / (prog + ".json")

    print("  -- " + prog)
    shutil.copyfile(PROG_DIR / (prog + ".mif"), IROM_MIF)
    window = rtl_window(tools["vsim"], vsim_line, config, prog)
    cycles = round((window["end_ns"] - window["start_ns"]) / CLOCK_NS)
    print("      RTL window %.0f - %.0f ns (%d cycles), checksum %s"
          % (window["start_ns"], window["end_ns"], cycles, window["checksum"]))

    # put this program's ROM contents into the gate netlist
    if index > 0 or args.skip_compile:
        if args.full_compile_each:
            run([tools["quartus_sh"], "--flow", "compile", PROJECT, "-c", rev],
                QUARTUS_DIR, "compile_" + tag + "_" + prog + ".log")
        else:
            run([tools["quartus_cdb"], PROJECT, "-c", rev, "--update_mif"],
                QUARTUS_DIR, "update_mif_" + tag + "_" + prog + ".log")
    run([tools["quartus_eda"], PROJECT, "-c", rev], QUARTUS_DIR, "eda_" + tag + "_" + prog + ".log")

    vo, tcl = find_netlist(rev)
    if index == 0:
        check_netlist(config, rev, tcl)
    this_hash = rom_hash(vo)
    if last_hash is not None and this_hash == last_hash:
        sys.exit("error: the gate netlist ROM did not change for " + prog +
                 ". update_mif did not take; rerun with --full-compile-each.")

    run_ns = int(window["end_ns"]) + GATE_MARGIN_NS + 10 * CLOCK_NS
    vcd = gate_vcd(tools["vsim"], config, seed, prog, vo, tcl, run_ns)
    print("      wrote %s (%.0f MB)" % (vcd.relative_to(ROOT), vcd.stat().st_size / 1e6))

    # line the RTL window up with the gate sim (reset release timing can differ)
    offset_ns = 0.0
    gate_core_en = vcd_first_rise(vcd, "CORE_EN~q")
    if gate_core_en is None:
        print("      warning: CORE_EN~q not found in the VCD; using the RTL window as is")
    else:
        offset_ns = gate_core_en - window["core_en_ns"]
        if abs(offset_ns) > 0.5:
            print("      gate sim is %+.0f ns from RTL; window shifted to match" % offset_ns)
    start_ns = int(round(window["start_ns"] + offset_ns))
    end_ns = int(round(window["end_ns"] + offset_ns))

    set_power_input(rev, vcd, start_ns, end_ns)
    run([tools["quartus_pow"], "--read_settings_files=on", "--write_settings_files=off",
         PROJECT, "-c", rev], QUARTUS_DIR, "pow_" + tag + "_" + prog + ".log")
    report = OUTPUT_FILES / (rev + ".pow.rpt")
    if not report.exists():
        sys.exit("error: no power report " + str(report))
    report_dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(report, report_dest)

    info = {
        "config": config, "seed": seed, "revision": rev, "program": prog,
        "rtl_start_ns": window["start_ns"], "rtl_end_ns": window["end_ns"],
        "gate_offset_ns": offset_ns, "start_ns": start_ns, "end_ns": end_ns,
        "cycles": cycles, "checksum": window["checksum"],
        "vcd": vcd.relative_to(ROOT).as_posix(),
        "commit": provenance["commit"],
        "uncommitted_changes": provenance["uncommitted_changes"],
    }
    info_dest.write_text(json.dumps(info, indent=2))

    if args.delete_vcd:
        vcd.unlink()

    summary, blocks, hierarchy = parse_pow_report(report_dest)
    metrics = core_metrics(hierarchy)
    print("      core dynamic power %.3f mW (+/- %.1f mW rounding)"
          % (metrics["core_mw"], metrics["core_rounding_error_mw"]))
    return this_hash


# ----------------------------------------------------------------------
# Summaries
# ----------------------------------------------------------------------
def summarize():
    """Build every CSV from the saved reports (works on partial runs too)."""
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    summary_rows = []
    hier_rows = []
    revisions = set()
    for info_path in sorted(REPORT_DIR.glob("*/*.json")):
        info = json.loads(info_path.read_text())
        report = info_path.with_suffix(".pow.rpt")
        if not report.exists():
            continue
        revisions.add(info["revision"])
        summary, blocks, hierarchy = parse_pow_report(report)
        row = {
            "config": info["config"], "seed": info["seed"], "program": info["program"],
            "cycles": info["cycles"], "checksum": info["checksum"],
            "window_start_ns": info["start_ns"], "window_end_ns": info["end_ns"],
        }
        row.update(core_metrics(hierarchy))
        row["total_dynamic_w"] = watts_value(summary.get("Total Dynamic Power Dissipation"))
        row["total_static_w"] = watts_value(summary.get("Total Static Power Dissipation (Before Savings)"))
        row["total_on_chip_w"] = watts_value(summary.get("Total On-Chip Power Dissipation"))
        for btype in ("Clock", "RAM", "Logic"):
            if btype in blocks:
                row[btype.lower() + "_dynamic_w"] = blocks[btype]["dynamic"]
                row[btype.lower() + "_static_w"] = blocks[btype]["static"]
        row["confidence"] = summary.get("Power Estimation Confidence", "")
        row["commit"] = info.get("commit", "")
        row["uncommitted_changes"] = info.get("uncommitted_changes", "")
        summary_rows.append(row)
        for h in hierarchy:
            hier_rows.append({
                "config": info["config"], "seed": info["seed"], "program": info["program"],
                "full_name": h["full_name"], "node": h["node"], "entity": h["entity"],
                "cumulative_w": h["cumulative_w"], "current_w": h["current_w"],
                "current_rounded": h["current_rounded"],
            })

    if not summary_rows:
        print("no finished runs in " + str(REPORT_DIR))
        return

    def write_csv(path, rows):
        keys = []
        for r in rows:
            for k in r:
                if k not in keys:
                    keys.append(k)
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            writer.writerows(rows)

    write_csv(RESULT_DIR / "summary.csv", summary_rows)
    write_csv(RESULT_DIR / "hierarchy.csv", hier_rows)
    write_csv(RESULT_DIR / "resources.csv", [parse_resources(r) for r in sorted(revisions)])

    # cross-config check: same cycles and checksum per program
    lines = ["Cross-config check (cycles and checksum must match):"]
    ok = True
    programs = []
    for r in summary_rows:
        if r["program"] not in programs:
            programs.append(r["program"])
    for prog in programs:
        runs = [r for r in summary_rows if r["program"] == prog]
        cycles = set(r["cycles"] for r in runs)
        sums = set(r["checksum"] for r in runs)
        if len(cycles) == 1 and len(sums) == 1:
            lines.append("  %-13s OK        %s cycles, checksum %s" % (prog, min(cycles), min(sums)))
        else:
            ok = False
            lines.append("  %-13s MISMATCH  cycles %s checksums %s" % (prog, sorted(cycles), sorted(sums)))

    def mean_core(config, prog):
        values = [r["core_mw"] for r in summary_rows if r["config"] == config and r["program"] == prog]
        if not values:
            return None
        return sum(values) / len(values)

    comparisons = [("H1 regfile", "ff_none", "m20k_none"),
                   ("H2 shifter", "m20k_none", "m20k_sh"),
                   ("H2 comparator", "m20k_none", "m20k_br")]
    lines.append("")
    lines.append("Core dynamic power, mW (everything under SINGLE_CORE, ROM included; mean over seeds)")
    lines.append("  %-13s %-14s %10s %10s %9s" % ("program", "comparison", "reference", "test", "change"))
    for prog in programs:
        for label, ref, test in comparisons:
            a = mean_core(ref, prog)
            b = mean_core(test, prog)
            if a is None or b is None:
                continue
            change = 100.0 * (b - a) / a
            lines.append("  %-13s %-14s %10.3f %10.3f %+8.1f%%" % (prog, label, a, b, change))
    lines.append("")
    lines.append("Rows printed as 0.001 W are rounded to 1 mW; see core_rounding_error_mw in summary.csv.")
    commits = sorted(set(str(r["commit"]) for r in summary_rows))
    lines.append("Commit(s): " + ", ".join(commits))
    text = "\n".join(lines)
    (RESULT_DIR / "comparison.txt").write_text(text + "\n")
    print("\n" + text)
    print("\nresults in " + str(RESULT_DIR.relative_to(ROOT)))
    if not ok:
        print("warning: configs disagree on cycles or checksum; a config changed program behavior")


# ----------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Single-core power matrix: register file x isolation x benchmark.")
    parser.add_argument("--configs", default=",".join(CONFIGS),
                        help="comma list from: " + ", ".join(CONFIGS))
    parser.add_argument("--programs", default=",".join(PROGRAMS),
                        help="comma list of programs in programs/power/")
    parser.add_argument("--seeds", default="1",
                        help="comma list of fitter seeds, e.g. 1,2,3,4,5 (one fit each)")
    parser.add_argument("--skip-compile", action="store_true",
                        help="reuse each revision's existing fit")
    parser.add_argument("--full-compile-each", action="store_true",
                        help="full compile per program instead of update_mif")
    parser.add_argument("--resume", action="store_true",
                        help="skip runs that already have a saved report")
    parser.add_argument("--delete-vcd", action="store_true",
                        help="delete each VCD after its power report is saved")
    parser.add_argument("--ff-regfile", default=None,
                        help="use this flip-flop regfile .vhd instead of the one from git history")
    parser.add_argument("--summarize-only", action="store_true",
                        help="only rebuild the CSVs from saved reports")
    args = parser.parse_args()

    if args.summarize_only:
        summarize()
        return

    configs = [c.strip() for c in args.configs.split(",") if c.strip()]
    programs = [p.strip() for p in args.programs.split(",") if p.strip()]
    seeds = [int(s) for s in args.seeds.split(",") if s.strip()]
    for c in configs:
        if c not in CONFIGS:
            sys.exit("error: unknown config " + c + " (choose from " + ", ".join(CONFIGS) + ")")

    provenance = check_checkout()
    for p in programs:
        if not (PROG_DIR / (p + ".mif")).exists():
            sys.exit("error: missing " + str(PROG_DIR / (p + ".mif")))
    if args.ff_regfile is not None and not Path(args.ff_regfile).exists():
        sys.exit("error: missing " + args.ff_regfile)

    tools = {
        "quartus_sh": find_tool("quartus_sh", QUARTUS_BIN),
        "quartus_cdb": find_tool("quartus_cdb", QUARTUS_BIN),
        "quartus_eda": find_tool("quartus_eda", QUARTUS_BIN),
        "quartus_pow": find_tool("quartus_pow", QUARTUS_BIN),
        "vsim": find_tool("vsim", QUESTA_BIN),
    }

    for d in (WORK, SRC_DIR, VCD_DIR, REPORT_DIR, RESULT_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)
    make_backups()

    try:
        make_sources(configs, args.ff_regfile)
        make_revisions(configs, seeds)
        started = time.time()

        for config in configs:
            vsim_line = None
            for seed in seeds:
                rev = revision_name(config, seed)
                tag = run_tag(config, seed)
                todo = []
                for prog in programs:
                    if args.resume and (REPORT_DIR / tag / (prog + ".json")).exists():
                        print("skip " + tag + " " + prog + " (already done)")
                    else:
                        todo.append(prog)
                if not todo:
                    continue
                if vsim_line is None:
                    vsim_line = compile_rtl(tools["vsim"], config)

                print("\n=== config " + config + ", seed " + str(seed) + " (revision " + rev + ")")
                # one fit per config and seed, built with the first program in the ROM
                shutil.copyfile(PROG_DIR / (todo[0] + ".mif"), IROM_MIF)
                if not args.skip_compile:
                    run([tools["quartus_sh"], "--flow", "compile", PROJECT, "-c", rev],
                        QUARTUS_DIR, "compile_" + tag + ".log")

                last_hash = None
                for index, prog in enumerate(todo):
                    last_hash = run_program(tools, vsim_line, config, seed, prog, index,
                                            last_hash, args, provenance)
                print("    elapsed so far: %.0f min" % ((time.time() - started) / 60.0))
    finally:
        restore_backups()

    summarize()


if __name__ == "__main__":
    main()
