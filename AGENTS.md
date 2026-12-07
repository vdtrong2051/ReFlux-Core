# ReFlux — active rebuild instructions

Read docs/development/REBUILD_A_EXECUTION.md and the current source before changing
the repository. Base D2 at 132006b; historical E1/Fix01 preserved at 6f007ad.
SUMO remains authoritative; all maps must derive from the verified fresh PBF.
Prioritize road shape, continuity, grade separation and vehicle alignment.
No Godot dependency in the active product. No E2 frontend expansion during A–C.
Preserve algorithmic invariants and replace obsolete tests with functional tests.
Do not mark native or visual gates passed without evidence. No automatic push
or destructive Git reset. Update current state and issue register after acceptance.
