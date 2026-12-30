---
name: engineering-computation-verifier
description: Deterministic numerical computation, SI/US dimensional analysis, dual-method independent cross-checking, and OOXML/JSON deliverable verification for physical engineering tasks (PELE, alien-sci, pele_calc_mcp).
---

# Engineering Computation & Verification Skill

Use this skill for any physical-engineering, scientific, numerical, or calculation-heavy task (including Kaggle PELE tasks, `aikit-pele-harness`, and `alien-sci` workloads).

## Non-Negotiable Rules

1. **Compute with code, never by hand.** Every derived number must come from an executable Python script, `pele_calc_mcp` tool call, or compiled Pure-Alien kernel (`alien/pele_eng_kernel.aln` / `alien-sci`).
2. **Dimensional homogeneity first.** Before writing any equation, declare the unit system (`SI` or `US Customary`), convert all inputs into one coherent base system (`N, m, s, K` or `kN, m, kPa`), and verify every formula's unit balance using `eng_convert_units` or explicit assertions.
   - Common unit traps to guard explicitly:
     - `E` in `GPa` (`1e6 kN/m^2`) vs `I` in `cm^4` (`1e-8 m^4`) -> `EI` in `kN*m^2 = E_GPa * 1e6 * I_cm4 * 1e-8`.
     - `kip*ft` vs `lbf*in`, `psf` vs `ksi`, `kPa` vs `MPa`, `mm` vs `m`, `CFM` vs `m^3/s`, `GPM` vs `L/s`.
     - Degrees vs radians in `sin`, `cos`, `tan` (Rankine, Terzaghi/Vesic bearing factors, Mohr-Coulomb).
3. **Dual-method independent cross-check.** Never trust a single formula implementation for a governing engineering quantity. Verify with a second independent method:
   - Structural beam deflection: closed-form superposition vs double numerical integration of `M(x)/EI` (assert relative delta `< 0.05%`).
   - Statics: check global force equilibrium `sum(Fx) = 0`, `sum(Fy) = 0` and moment equilibrium `sum(M) = 0` (residual `< 1e-6`).
   - Iterative solvers (Colebrook-White, consolidation, slope stability): verify residual substitution back into the original governing equation.
   - Order-of-magnitude and physical-bounds sanity: check sign, monotonicity, limiting cases (`w=0 -> delta=0`, `phi=0 -> Ka=Kp=1, Nc=5.14159`).
4. **Reject silent numeric corruption.** Assert `math.isfinite(x)` on every output before writing JSON/CSV/XLSX. Zero `NaN`, `Infinity`, `"TODO"`, `"TBD"`, or Excel formula errors (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#N/A`, `#NUM!`).

## Deterministic Tooling Workflow

1. **Use `pele_calc_mcp` (stdio MCP server)** when attached via `--mcp-server "pele-calc=python3 tools/pele_calc_mcp.py"` or `alien-harness --mcp-stdio`:
   - `eng_convert_units`: exact SI <-> US conversions with dimension-mismatch rejection.
   - `eng_beam_simply_supported` / `eng_beam_cantilever` / `eng_column_euler_buckling`
   - `eng_diaphragm_lateral` / `eng_seismic_elf`
   - `eng_geotech_bearing` / `eng_footing_settlement` / `eng_shoring_rankine`
   - `eng_mep_hydraulics_cooling` (`cooling`, `pipe`, `fire_astm_e119`)
   - `eng_rul_broadcast_shim`: scalar -> 8-wide arena broadcast for `packs/pele-engineering-pack.json` (`rul-mcp-wasm`).
   - `eng_verify_numbers`: independent tolerance audit (`|got - ref| <= rel_tol * max(1e-9, |ref|)`).
2. **Use `alien-sci` Pure-Alien libraries** (`/Users/tonynguyen/.gemini/antigravity/scratch/alienlang/alien-sci/lib/`) for high-precision compiled solvers when deeper FEM, CFD, psychrometrics, heat conduction, hydraulics, or optimization is needed.
3. **Inspect every deliverable on disk before finalizing:**
   - Re-open JSON with `json.loads` and verify exact key names, types (`bool` vs string `"true"`), and units.
   - Re-open `.xlsx`/`.docx`/`.pptx`/`.zip` with `zipfile.ZipFile` + `xml.etree.ElementTree` to confirm valid OOXML parts and zero cached formula error tokens.
   - Run `verify.check` (or `python3 -m unittest`) and never claim PASS without recorded exit code 0.
