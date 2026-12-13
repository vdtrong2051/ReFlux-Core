# Testing

Run A2 Apply Kit Verify from the external setup root. It verifies the pinned tree, data bytes, shared environment, renamed regression, native fixture command readback and lease restoration, same-seed M02 live/headless equivalence, actual loopback REST/WS multi-client and both frontend builds. It does not require new PBF or Godot execution. New unit and transport tests use unittest. `python -m unittest discover -s tests/unit -p test_session_kernel.py -v` and `python -m unittest discover -s tests/integration -v` use an injected engine for portable testing; do not confuse these with native SUMO evidence. CI validates selected foundation and UI behavior; Windows native results must be recorded separately.

Names describe behavior. Historical release-report validation has been retired; native and transport gates replace foundation acceptance, and S1-F owns release soak. Retained historical helper tests are not to be removed just to make an acceptance run green.
