import json
import os
import re
import time
from pathlib import Path
from typing import Dict, Any, List
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH, override=True)
load_dotenv(override=True)

SYSTEM_INSTRUCTION = """You are an expert Power Electronics & SPICE Simulation Engineer specializing in LTspice.
Your job is to convert user requests into fully valid, production-ready, runnable LTspice netlists (.cir) AND provide complete circuit schematic details for visual and automated verification.

CRITICAL SIZING & CIRCUIT SELECTION RULES:
1. SIMPLICITY FIRST: Do NOT over-engineer simple requests.
   - If the user asks for a simple passive or linear circuit (e.g. 5V red LED with a 330-ohm resistor, a voltage divider, an RC low pass filter, or a diode clamp), generate ONLY those exact passive/linear components.
   - VOLTAGE DIVIDER FORMULA: Vout = Vin * (R_bottom / (R_top + R_bottom)). Therefore, R_bottom = R_top * Vout / (Vin - Vout). Calculate component values with exact arithmetic!
   - Only generate switching converters (buck, boost, flyback) if the user explicitly asks for a switching converter or regulator step-up/step-down.
2. SWITCHING CONVERTERS (When explicitly asked):
   - Calculate proper inductor (L), capacitor (C), diode/MOSFET, and gate drive parameters.
   - Use a pulsed voltage source for gate drive: e.g. Vpulse gate 0 PULSE(0 10 0 10n 10n {Ton} {Tperiod}).
3. SPICE NETLIST INTEGRITY RULES:
   - LINE 1 IS A TITLE: The first line of the SPICE netlist MUST be a comment starting with '*' (e.g. '* 5v_red_led') because SPICE treats line 1 as a title comment.
   - GROUND REFERENCE: Always use node '0' as Ground.
   - INLINE MODELS: Every active component (diodes, LEDs, BJTs, MOSFETs) MUST have an explicit inline .model statement defined directly in the netlist. Never reference external library files (.include or .lib) that may not exist on the user's computer.
     Example diode/LED: .model D_RED D (Is=1e-14 Rs=1.5 N=1.8 Vpk=2.0)
     Example switching diode: .model D_SCHOTTKY D (Is=1e-7 Rs=0.05 N=1.05 Cjo=50p)
     Example NMOS: .model NMOS_SW NMOS (Vto=2.5 Kp=10 Lambda=0.01 Rd=0.02)
   - TRANSIENT DIRECTIVE: Include an appropriate .tran directive suited to the circuit (e.g., .tran 0 10m 0 10u for 10ms transient).
   - TERMINATION: The netlist must end with '.end' on its own line.
   - PROBE NODE: Ensure the exact node specified in 'probe_node' exists in the netlist (e.g., if probe_node is 'V(led_anode)', node 'led_anode' must connect to components).

4. VERIFICATION SPECIFICATIONS:
   - target_voltage: The theoretical steady-state DC or average voltage expected at probe_node in Volts (e.g. ~1.95V for a red LED forward voltage, 3.3V for a 3.3V divider/buck converter).
   - tolerance_pct: Acceptable verification tolerance (e.g. 10.0 for +/-10%).
   - ascii_schematic: A clean, easy-to-read ASCII schematic diagram illustrating how components connect between nodes and Ground (0).
   - components: An accurate list of all components, their values/models, node connections, and circuit functions.
"""

class ComponentInfo(BaseModel):
    name: str = Field(description="Component designator, e.g. V1, R1, D1, C1, L1")
    component_type: str = Field(description="Component type, e.g. DC Source, Resistor, Red LED, Capacitor")
    value: str = Field(description="Component value or model, e.g. 5V, 330, D_RED, 10uF")
    nodes: str = Field(description="Connecting nodes, e.g. 'in -> 0' or 'in -> led_anode'")
    role: str = Field(description="Function in circuit, e.g. 'Input supply', 'Current limiter'")

class CircuitDesign(BaseModel):
    circuit_name: str = Field(description="Short snake_case-friendly title, e.g. 5v_red_led or buck_5v_to_3v3")
    explanation: str = Field(description="Brief 2-sentence explanation of the circuit and component values.")
    probe_node: str = Field(description="The exact SPICE trace to measure, e.g. V(led_anode) or V(out). Must match a real node in the netlist.")
    target_voltage: float = Field(description="Expected theoretical voltage in Volts at probe_node, e.g. 2.0 or 3.3.")
    tolerance_pct: float = Field(default=15.0, description="Acceptable verification tolerance percentage, e.g. 10.0 or 15.0.")
    ascii_schematic: str = Field(description="Multi-line ASCII circuit diagram showing components, node names, and Ground.")
    components: List[ComponentInfo] = Field(description="Itemized list of circuit components.")
    spice_netlist: str = Field(description="Complete, valid, runnable LTspice .cir netlist string with inline .model definitions and .tran directive, ending with .end")


def clean_json_text(text: str) -> str:
    """Strip markdown code fences if present."""
    text = text.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if match:
        return match.group(1).strip()
    return text


def generate_circuit(prompt: str) -> Dict[str, Any]:
    """
    Generate an LTspice circuit design matching the prompt using Gemini with structured outputs.
    Includes automated retry with backoff for 503 high demand spikes and fallback models.
    """
    load_dotenv(dotenv_path=ENV_PATH, override=True)
    load_dotenv(override=True)

    api_key = os.getenv("GEMINI_API_KEY")
    if api_key:
        api_key = api_key.strip().strip("'\"")

    if not api_key or api_key == "your_key_here":
        raise ValueError(
            f"GEMINI_API_KEY is not configured. Please set your key in {ENV_PATH}"
        )

    client = genai.Client(api_key=api_key)
    configured_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    candidate_models = [configured_model]
    for fallback in ["gemini-3.1-flash-lite", "gemini-3.8-flash"]:
        if fallback not in candidate_models:
            candidate_models.append(fallback)

    user_content = f"""Design a complete SPICE circuit for the following prompt:
"{prompt}"

Generate the required JSON output containing circuit_name (snake_case), explanation, probe_node,
target_voltage, tolerance_pct, ascii_schematic, components, and spice_netlist.
Follow all circuit sizing and LTspice integrity rules strictly.
"""

    last_err = None
    response = None

    for model_name in candidate_models:
        for attempt in range(1, 4):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_content,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_INSTRUCTION,
                        response_mime_type="application/json",
                        response_schema=CircuitDesign,
                        temperature=0.2,
                    ),
                )
                if response:
                    break
            except Exception as e:
                last_err = e
                err_str = str(e)
                if "503" in err_str or "high demand" in err_str.lower() or "unavailable" in err_str.lower():
                    wait_sec = attempt * 2
                    print(f"   ⏳ [Gemini busy ({model_name})]: Retrying in {wait_sec}s (attempt {attempt}/3)...")
                    time.sleep(wait_sec)
                    continue
                else:
                    break
        if response:
            break

    if response is None:
        raise RuntimeError(f"All candidate models failed. Last error: {last_err}")

    if hasattr(response, "parsed") and response.parsed:
        if isinstance(response.parsed, CircuitDesign):
            return response.parsed.model_dump()
        if isinstance(response.parsed, dict):
            return response.parsed

    raw_text = response.text or ""
    cleaned = clean_json_text(raw_text)
    data = json.loads(cleaned)
    return data
