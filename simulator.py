import os
import re
import tempfile
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Optional
from dotenv import load_dotenv
import numpy as np

os.environ.setdefault("MPLCONFIGDIR", tempfile.gettempdir())

# Non-interactive Agg backend to avoid blocking terminal
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH, override=True)
load_dotenv(override=True)

def get_outputs_dir() -> Path:
    p = Path(os.getenv("OUTPUT_DIR", "outputs"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_images_dir() -> Path:
    env_dir = os.getenv("SPICE_IMAGES_DIR")
    if env_dir and env_dir.strip():
        p = Path(env_dir.strip())
    else:
        p = get_outputs_dir()
    p.mkdir(parents=True, exist_ok=True)
    return p


DEFAULT_LTSPICE_PATHS = [
    os.getenv("LTSPICE_EXE", ""),
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\ADI\LTspice\LTspice.exe"),
    r"C:\Program Files\ADI\LTspice\LTspice.exe",
    r"C:\Program Files\LTC\LTspiceXVII\XVIIx64.exe",
    r"C:\Program Files (x86)\LTC\LTspiceXVII\XVIIx86.exe",
]


def find_ltspice_executable() -> str:
    """Find valid LTspice executable path or return configured default."""
    for path in DEFAULT_LTSPICE_PATHS:
        if path and os.path.isfile(path):
            return path
    env_path = os.getenv("LTSPICE_EXE", "")
    if env_path and os.path.isfile(env_path):
        return env_path
    return os.path.expandvars(r"%LOCALAPPDATA%\Programs\ADI\LTspice\LTspice.exe")


def sanitize_circuit_name(name: str) -> str:
    """Ensure circuit name is a clean snake_case filename."""
    cleaned = re.sub(r"[^\w\-]+", "_", name.strip().lower())
    return re.sub(r"_+", "_", cleaned).strip("_") or "circuit"


def match_trace_name(available_traces, probe_node: str) -> str:
    """
    Case-insensitive trace matching for raw LTspice traces.
    Handles 'V(out)', 'v(out)', 'out', etc.
    """
    cleaned = probe_node.strip()

    if cleaned in available_traces:
        return cleaned

    lower_map = {t.lower(): t for t in available_traces}
    if cleaned.lower() in lower_map:
        return lower_map[cleaned.lower()]

    v_wrap = f"v({cleaned.lower()})"
    if v_wrap in lower_map:
        return lower_map[v_wrap]

    if cleaned.lower().startswith("v(") and cleaned.endswith(")"):
        inner = cleaned[2:-1].strip()
        if inner.lower() in lower_map:
            return lower_map[inner.lower()]

    for t in available_traces:
        if cleaned.lower() in t.lower() and t.lower().startswith("v("):
            return t

    available_v = [t for t in available_traces if t.lower().startswith("v(")]
    raise KeyError(
        f"Probe trace '{probe_node}' not found in .raw file.\nAvailable voltage traces: {available_v}"
    )


def read_log_details(log_path: Path) -> Dict[str, Any]:
    """Parse LTspice .log file for operating point, convergence, and execution stats."""
    if not log_path.exists():
        return {"converged": False, "elapsed_time": 0.0, "errors": "No log file found"}

    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()

        lines = content.splitlines()
        error_lines = [
            line.strip() for line in lines
            if any(kw in line.lower() for kw in ["error", "fatal", "singular matrix", "trouble", "failed", "warning:"])
        ]

        converged = "Direct Newton iteration succeeded" in content or "pseudo transient" in content or len(error_lines) == 0

        time_match = re.search(r"Total elapsed time:\s*([0-9.]+)\s*seconds", content)
        elapsed = float(time_match.group(1)) if time_match else 0.0

        return {
            "converged": converged,
            "elapsed_time": elapsed,
            "errors": "\n".join(error_lines) if error_lines else "",
            "raw_log": content
        }
    except Exception as e:
        return {"converged": False, "elapsed_time": 0.0, "errors": str(e), "raw_log": ""}


def plot_dual_panel_verification(
    time_arr: np.ndarray,
    volt_arr: np.ndarray,
    probe_label: str,
    circuit_name: str,
    target_v: float,
    tol_pct: float,
    final_v: float,
    v_min: float,
    v_max: float,
    ripple_v: float,
    error_pct: float,
    is_verified: bool,
    ascii_schematic: str,
    components: List[Dict[str, Any]],
    png_path: Path
) -> None:
    """
    Generate a 2-panel master image:
    Panel 1 (Left): Visual Circuit Schematic, Components Topology & Verification Badge.
    Panel 2 (Right): Transient Voltage Waveform with Target Bands & Steady-State Metrics.
    """
    fig, (ax_circuit, ax_wave) = plt.subplots(1, 2, figsize=(15, 6.5), facecolor="#14213D", gridspec_kw={"width_ratios": [1.1, 1.3]})

    # ------------------ LEFT PANEL: CIRCUIT & VERIFICATION ------------------
    ax_circuit.set_facecolor("#1A2B4C")
    ax_circuit.axis("off")

    # Header badge
    badge_color = "#34D399" if is_verified else "#EF4444"
    badge_status = "[VERIFIED] CIRCUIT WORKING PERFECTLY" if is_verified else "[FAILED] OUT OF SPECIFICATION"

    ax_circuit.text(
        0.5, 0.94, badge_status,
        transform=ax_circuit.transAxes,
        ha="center", va="center",
        fontsize=12, fontweight="bold",
        color="#14213D",
        bbox=dict(boxstyle="round,pad=0.5", facecolor=badge_color, edgecolor="none")
    )

    # Subheading
    ax_circuit.text(
        0.5, 0.86, f"Circuit: {circuit_name}",
        transform=ax_circuit.transAxes,
        ha="center", va="center",
        fontsize=11, fontweight="bold", color="#F4E0E0"
    )

    # ASCII Schematic Block
    schematic_clean = ascii_schematic.strip()
    if len(schematic_clean.splitlines()) > 9:
        schematic_clean = "\n".join(schematic_clean.splitlines()[:9])

    ax_circuit.text(
        0.05, 0.54, schematic_clean,
        transform=ax_circuit.transAxes,
        ha="left", va="center",
        family="monospace", fontsize=8.5,
        color="#38BDF8",
        bbox=dict(boxstyle="square,pad=0.6", facecolor="#14213D", edgecolor="#F4E0E0", alpha=0.9, lw=0.8)
    )

    # Component list summary
    comp_lines = ["COMPONENTS & TOPOLOGY:"]
    for c in components[:4]:
        name = c.get("name", "")
        ctype = c.get("component_type", "")
        val = c.get("value", "")
        nodes = c.get("nodes", "")
        comp_lines.append(f"• {name} ({ctype}): {val}  [{nodes}]")

    ax_circuit.text(
        0.05, 0.23, "\n".join(comp_lines),
        transform=ax_circuit.transAxes,
        ha="left", va="center",
        family="sans-serif", fontsize=8.5,
        color="#F4E0E0"
    )

    # Verification Metrics Card
    metrics_text = (
        f"Target Voltage: {target_v:.3f} V (±{tol_pct}%)\n"
        f"Measured Output: {final_v:.3f} V | Error: {error_pct:.2f}%\n"
        f"Ripple (Vpp): {ripple_v * 1000:.2f} mV"
    )
    ax_circuit.text(
        0.05, 0.07, metrics_text,
        transform=ax_circuit.transAxes,
        ha="left", va="center",
        family="monospace", fontsize=8.5,
        color="#F4E0E0",
        bbox=dict(boxstyle="round,pad=0.4", facecolor="#24385E", edgecolor="#34D399" if is_verified else "#EF4444", lw=1.2)
    )

    # ------------------ RIGHT PANEL: WAVEFORM GRAPH ------------------
    ax_wave.set_facecolor("#1A2B4C")

    # Time scaling
    max_t = float(np.max(time_arr)) if len(time_arr) > 0 else 0.001
    if max_t < 1e-3:
        time_scaled = time_arr * 1e6
        t_unit = "µs"
    elif max_t < 1.0:
        time_scaled = time_arr * 1e3
        t_unit = "ms"
    else:
        time_scaled = time_arr
        t_unit = "s"

    # Plot tolerance acceptance band if target > 0
    if target_v > 0:
        band_min = target_v * (1 - tol_pct / 100.0)
        band_max = target_v * (1 + tol_pct / 100.0)
        ax_wave.fill_between(
            time_scaled, band_min, band_max,
            color="#34D399", alpha=0.12,
            label=f"Acceptance Band (±{tol_pct}%)"
        )
        ax_wave.axhline(target_v, color="#FBBF24", linestyle=":", linewidth=1.4, alpha=0.9, label=f"Target = {target_v:.3f} V")

    # Plot wave
    ax_wave.plot(time_scaled, volt_arr, color="#FF5B5B", linewidth=2.2, label=f"Measured {probe_label}")

    # Steady-state line
    ax_wave.axhline(final_v, color="#34D399", linestyle="--", linewidth=1.5, alpha=0.9, label=f"Steady-State = {final_v:.3f} V")

    ax_wave.set_title("LTspice Transient Analysis Waveform", fontsize=12, fontweight="bold", color="#F4E0E0", pad=10)
    ax_wave.set_xlabel(f"Time ({t_unit})", fontsize=10, color="#F4E0E0", labelpad=6)
    ax_wave.set_ylabel("Voltage (V)", fontsize=10, color="#F4E0E0", labelpad=6)

    ax_wave.grid(True, linestyle=":", color="#F4E0E0", alpha=0.2)
    ax_wave.tick_params(colors="#F4E0E0", labelsize=9)
    for spine in ax_wave.spines.values():
        spine.set_color("#F4E0E0")
        spine.set_alpha(0.3)

    legend = ax_wave.legend(facecolor="#14213D", edgecolor="#F4E0E0", labelcolor="#F4E0E0", fontsize=8.5, loc="lower right")
    legend.get_frame().set_alpha(0.85)

    plt.tight_layout()
    fig.savefig(png_path, dpi=200, facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)


def extract_time_axis(raw) -> np.ndarray:
    """Extract time axis with fallback for PyLTSpice/spicelib raw formats."""
    try:
        axis = raw.get_axis()
        if axis is not None and len(axis) > 0:
            return np.asarray(axis, dtype=float)
    except Exception:
        pass

    for t_name in raw.get_trace_names():
        if t_name.lower() == "time":
            return np.asarray(raw.get_trace(t_name).get_wave(), dtype=float)

    raise ValueError("Could not extract time axis from simulation output.")


def run_simulation(
    circuit_name: str,
    spice_netlist: str,
    probe_node: str,
    target_voltage: float = 0.0,
    tolerance_pct: float = 15.0,
    ascii_schematic: str = "",
    components: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """
    Save netlist to outputs/, run batch LTspice, parse raw waveforms,
    run full automated verification against target specs, and generate dual-panel schematic & waveform plot.
    """
    components = components or []
    clean_name = sanitize_circuit_name(circuit_name)
    outputs_dir = get_outputs_dir()
    images_dir = get_images_dir()
    cir_path = outputs_dir / f"{clean_name}.cir"
    raw_path = outputs_dir / f"{clean_name}.raw"
    log_path = outputs_dir / f"{clean_name}.log"
    png_path = images_dir / f"{clean_name}.png"

    # 1. Write netlist
    cir_path.write_text(spice_netlist.strip() + "\n", encoding="utf-8")

    # 2. Check LTspice executable
    ltspice_exe = find_ltspice_executable()
    if not os.path.isfile(ltspice_exe):
        raise FileNotFoundError(
            f"LTspice executable not found at '{ltspice_exe}'.\n"
            f"Please ensure LTspice is installed and check LTSPICE_EXE in your .env file."
        )

    # 3. Run LTspice in batch mode (-Run and -b are required for modern ADI LTspice)
    try:
        subprocess.run(
            [ltspice_exe, "-Run", "-b", str(cir_path.resolve())],
            check=True,
            timeout=30,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(outputs_dir.resolve()),
        )
    except subprocess.TimeoutExpired:
        log_data = read_log_details(log_path)
        raise RuntimeError(f"Simulation timed out after 30s.\nLTspice Log:\n{log_data['errors']}")
    except subprocess.CalledProcessError as e:
        log_data = read_log_details(log_path)
        raise RuntimeError(f"LTspice failed with exit code {e.returncode}.\nLTspice Log:\n{log_data['errors']}")

    # 4. Check .raw file
    if not raw_path.exists():
        log_data = read_log_details(log_path)
        raise RuntimeError(f"Simulation completed but .raw file was not found.\nLTspice Log:\n{log_data['errors']}")

    # 5. Parse with PyLTSpice
    try:
        from PyLTSpice import RawRead
    except ImportError:
        raise ImportError("PyLTSpice is not installed. Run: pip install PyLTSpice")

    raw = RawRead(str(raw_path.resolve()))
    matched_trace = match_trace_name(raw.get_trace_names(), probe_node)

    time_arr = extract_time_axis(raw)
    volt_arr = np.asarray(raw.get_trace(matched_trace).get_wave(), dtype=float)

    if len(time_arr) == 0 or len(volt_arr) == 0:
        raise ValueError("LTspice output .raw file contains empty waveform data.")

    # 6. Steady-state analysis from last 10%
    n_points = len(volt_arr)
    window_pts = max(1, int(n_points * 0.10))
    steady_window = volt_arr[-window_pts:]

    final_voltage = float(volt_arr[-1])
    min_voltage = float(np.min(steady_window))
    max_voltage = float(np.max(steady_window))
    ripple_voltage = float(max_voltage - min_voltage)

    # 7. Verification checks
    log_info = read_log_details(log_path)
    is_converged = log_info["converged"]

    if target_voltage > 0:
        voltage_error_pct = abs(final_voltage - target_voltage) / target_voltage * 100.0
        is_within_tolerance = voltage_error_pct <= tolerance_pct
    else:
        voltage_error_pct = 0.0
        is_within_tolerance = True

    # Stability: ripple shouldn't exceed 15% of voltage or 0.5V
    is_stable = ripple_voltage <= max(0.5, abs(final_voltage) * 0.15)
    is_verified = bool(is_converged and is_within_tolerance and is_stable)

    # 8. Render Dual-Panel Image (Circuit Schematic + Waveform)
    plot_dual_panel_verification(
        time_arr=time_arr,
        volt_arr=volt_arr,
        probe_label=matched_trace,
        circuit_name=clean_name,
        target_v=target_voltage,
        tol_pct=tolerance_pct,
        final_v=final_voltage,
        v_min=min_voltage,
        v_max=max_voltage,
        ripple_v=ripple_voltage,
        error_pct=voltage_error_pct,
        is_verified=is_verified,
        ascii_schematic=ascii_schematic,
        components=components,
        png_path=png_path
    )

    return {
        "verified": is_verified,
        "circuit_name": clean_name,
        "probe_node": matched_trace,
        "final_voltage": round(final_voltage, 4),
        "target_voltage": round(target_voltage, 4),
        "min_voltage": round(min_voltage, 4),
        "max_voltage": round(max_voltage, 4),
        "ripple_voltage": round(ripple_voltage, 4),
        "voltage_error_pct": round(voltage_error_pct, 2),
        "tolerance_pct": tolerance_pct,
        "is_converged": is_converged,
        "is_stable": is_stable,
        "is_within_tolerance": is_within_tolerance,
        "elapsed_time": log_info["elapsed_time"],
        "cir_path": str(cir_path.resolve()),
        "png_path": str(png_path.resolve()),
        "raw_path": str(raw_path.resolve()),
        "points_count": n_points,
    }
