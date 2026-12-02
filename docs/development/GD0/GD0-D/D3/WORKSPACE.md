# D3 — Operational Workspace

Baseline: accepted D2 PR #12 (`fc5983a114b359572c20f9c909b9f945b437d985`). Local synthetic simulation only. B09 and the D1/D2 execution path remain authoritative. New browser adapter is same-origin, bounded and calls the existing dispatcher. It never sends the internal TCP credential to the browser. Trusted local operator, not per-device authentication.

## Operate

- Use `reflux.ps1 start` (or `demo`) as in C5. In Command Center open **Điều hành**. Choose a configured actor and target; selecting a supported lane, junction or signal in the map also selects the corresponding target. Select a requested action; inspection is read-only, mutation requires a second confirmation. Current leases come from the Simulator's verified readbacks, separately from command history. Unknown command outcomes can be reconciled using the original ID.
- No approved policy: observe only. Configure IOC, zones and actors in the existing Registry. The policy draft form accepts `actor_ids`, `targets` (IDs mapped to `{kind,zone}`) and `constraints` as defined by `shared/contracts/control_v1.py`. Draft generation does not activate policy. Review it, save as `d2-policy.json` in the external ReFlux runtime home, stop and restart the managed session. The supervisor retains its policy snapshot. See D2 CONTROL.md. Do not edit the live snapshot.
- Godot shows the currently active lease count, first target/action and fallback in the footer. Existing actual vehicle/signal rendering remains in place; lane coloring and physical UAV simulation are not part of D3.

## Acceptance

Separate native stages: production build/static regression, D1/D2/C6 and D3 tests, architecture audit, browser layout/read-only preflight, integrated benchmark. The 1000-vehicle run retains the C4-B 600-tick receipt/draw/SUMO/FPS/identity gates. It sends six real UI commands (inspection, speed reduction, restore, invalid speed rejection, fallback, restore); verifies readback and Godot lease observation; checks role filtering and confirmation. D2 actual signal/lane actuation acceptance is retained separately; the D3 benchmark does not exercise every signal/lane action through the browser. No 30-minute soak repeat in D3. Windows acceptance and CI required before merge. GĐ0-E remains separate.
