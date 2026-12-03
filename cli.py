import sys
import os
import subprocess
from pathlib import Path
from dotenv import load_dotenv

ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH, override=True)
load_dotenv(override=True)

from agent import generate_circuit
from simulator import run_simulation

BANNER = r"""
================================================================================
       ⚡ POWER CIRCUIT AI-LITE: SCHEMATIC & VERIFICATION CLI ⚡
      Natural Language -> Schematic & Netlist -> Headless LTspice Sim
================================================================================
Type your circuit request (or type 'exit' / 'quit' to quit).
Examples:
  * "5V red LED with 330 ohm resistor"
  * "12V to 3.3V voltage divider with 10k top resistor"
  * "RC low pass filter with 1k resistor and 1uF capacitor, 5V input"
  * "12V to 5V buck converter switching at 100kHz with 33uH and 47uF"
--------------------------------------------------------------------------------
"""


def print_box(title: str, content: str, width: int = 80) -> None:
    line = "-" * width
    print(f"\n{line}")
    print(f"[ {title} ]")
    print(line)
    print(content)
    print(line)


def main():
    print(BANNER)
    last_png_path = None

    while True:
        try:
            print("\nEnter circuit prompt (or 'open' to view last image):")
            prompt = input(">> ").strip()

            if not prompt:
                continue

            if prompt.lower() in ["exit", "quit", "q"]:
                print("\nExiting Power Circuit AI-Lite. Goodbye! 👋")
                sys.exit(0)

            if prompt.lower() in ["open", "view", "show"]:
                if last_png_path and os.path.exists(last_png_path):
                    print(f"Opening {last_png_path}...")
                    os.startfile(last_png_path)
                else:
                    print("No simulation plot generated yet.")
                continue

            # Step 1: Gemini Agent
            print("\n[1/3] 🤖 Synthesizing circuit architecture & SPICE netlist with Gemini...")
            try:
                circuit_data = generate_circuit(prompt)
            except Exception as e:
                print(f"❌ [Error in Gemini Generation]: {e}")
                continue

            circuit_name = circuit_data.get("circuit_name", "circuit")
            explanation = circuit_data.get("explanation", "")
            probe_node = circuit_data.get("probe_node", "V(out)")
            spice_netlist = circuit_data.get("spice_netlist", "")
            target_voltage = float(circuit_data.get("target_voltage", 0.0))
            tolerance_pct = float(circuit_data.get("tolerance_pct", 15.0))
            ascii_schematic = circuit_data.get("ascii_schematic", "")
            components = circuit_data.get("components", [])

            # Step 2: Headless LTspice Simulation & Automated Verification
            print(f"[2/3] ⚙️  Running headless LTspice simulation for '{circuit_name}'...")
            try:
                sim_result = run_simulation(
                    circuit_name=circuit_name,
                    spice_netlist=spice_netlist,
                    probe_node=probe_node,
                    target_voltage=target_voltage,
                    tolerance_pct=tolerance_pct,
                    ascii_schematic=ascii_schematic,
                    components=components,
                )
            except Exception as e:
                print(f"❌ [Error in LTspice Simulation]:\n{e}")
                print_box("FAILED SPICE NETLIST", spice_netlist)
                continue

            last_png_path = sim_result["png_path"]

            # Step 3: Parse and Verify
            print("[3/3] 📊 Evaluating automated circuit verification checks...")

            v_final = sim_result["final_voltage"]
            v_target = sim_result["target_voltage"]
            v_min = sim_result["min_voltage"]
            v_max = sim_result["max_voltage"]
            v_ripple = sim_result["ripple_voltage"]
            err_pct = sim_result["voltage_error_pct"]
            tol = sim_result["tolerance_pct"]
            probe = sim_result["probe_node"]
            is_verified = sim_result["verified"]

            # ------------------ PRINT CIRCUIT SCHEMATIC ------------------
            print("\n" + "=" * 80)
            print(f"  📐 VISUAL CIRCUIT SCHEMATIC: {circuit_name.upper()}")
            print("=" * 80)
            if ascii_schematic:
                print(ascii_schematic)
            
            # Components table
            if components:
                print("\nItemized Circuit Components:")
                print(f"  {'Designator':<12} {'Type':<18} {'Value / Model':<18} {'Connections':<20} {'Role'}")
                print("  " + "-" * 76)
                for c in components:
                    print(f"  {c.get('name',''):<12} {c.get('component_type',''):<18} {c.get('value',''):<18} {c.get('nodes',''):<20} {c.get('role','')}")

            # ------------------ PRINT VERIFICATION REPORT ------------------
            print("\n" + "=" * 80)
            if is_verified:
                print("  🏆 VERIFICATION RESULT: ✅ PASS - CIRCUIT WORKING PERFECTLY")
            else:
                print("  ⚠️ VERIFICATION RESULT: ❌ FAIL - OUT OF SPECIFICATION")
            print("=" * 80)

            c_status = "PASS" if sim_result["is_converged"] else "FAIL"
            print(f"  [✓] SPICE Convergence   : {c_status} (Newton Operating Point solved in {sim_result['elapsed_time']:.3f}s)")

            if v_target > 0:
                v_status = "PASS" if sim_result["is_within_tolerance"] else "FAIL"
                print(f"  [{'✓' if v_status=='PASS' else '✗'}] Target Voltage Check : {v_status} (Target: {v_target:.3f} V | Measured: {v_final:.3f} V | Error: {err_pct:.2f}%)")
                print(f"  [{'✓' if v_status=='PASS' else '✗'}] Tolerance Criterion  : {v_status} (Allowable Margin: ±{tol:.1f}%)")
            else:
                print(f"  [✓] Measured Voltage    : {v_final:.3f} V")

            s_status = "PASS" if sim_result["is_stable"] else "FAIL"
            print(f"  [{'✓' if s_status=='PASS' else '✗'}] Stability & Ripple    : {s_status} (Peak-to-Peak Ripple: {v_ripple*1000:.2f} mV)")

            # Explanation
            print(f"\n  • Circuit Function      : {explanation}")
            print(f"  • Probed Node Trace     : {probe}")

            # Netlist Box
            print_box("GENERATED LTspice NETLIST (.cir)", spice_netlist)

            # Artifacts summary
            print("📁 OUTPUT ARTIFACTS:")
            print(f"  ├── Dual-Panel Image (Schematic + Waveform) : {sim_result['png_path']}")
            print(f"  ├── SPICE Netlist File                      : {sim_result['cir_path']}")
            print(f"  └── Raw Simulation Data                     : {sim_result['raw_path']}")
            print("=" * 80)
            print("💡 Tip: Type 'open' to launch the dual-panel diagram in your default image viewer.")

        except KeyboardInterrupt:
            print("\n\nOperation interrupted by user. Exiting...")
            sys.exit(0)
        except Exception as e:
            print(f"\n❌ Unexpected error: {e}")


if __name__ == "__main__":
    main()
