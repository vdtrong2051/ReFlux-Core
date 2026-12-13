# A1 decisions
- Use `s1/restructure` at exact GD2 integration base; leave main and prior branches untouched.
- Keep source packages and tests; migrate selected frontend/map sources without activating R6 runtime. No full directory relocation yet.
- One shared Python environment, system SUMO and Node, shared pip/npm/data cache; no per-kit environments. Keep frontend lockfiles as-is.
- Restore tracked R2 networks, demands, events, catalog and GIS. Defer raw PBF/terrain reacquisition to B1. No fake restoration of lost evidence.
- Local A1 PASS needs real 18-gate evidence. A2/A3 still required for G0. No auto commit or push.
