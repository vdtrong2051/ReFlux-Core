# Reliability gate (not measured yet)

C5 accepted 305/305 and 600/600 frames at each load; 1000-car p95 canvas 38.89 ms, p95 SUMO step 40.33 ms. C6 will collect new reports in the clean clone. See FOUNDATION_ACCEPTANCE.md for exact soak/repeated lifecycle gates. Use `workspace/stages/reliability/...`, `workspace/stages/soak/...`, and `workspace/suite_report.json` in Evidence. Tests must not change simulator safety or thresholds. Actual results pending; no GPU memory leak certification, no real-corridor workload validation.
