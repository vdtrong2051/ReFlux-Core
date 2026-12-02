# ReFlux C5 — Developer tooling and managed runtime

C5 is a developer/desktop operations layer. SUMO remains the exclusive traffic authority; Godot owns the local interactive simulator connection; FastAPI owns SQLite. No new command path from IOC, no TraCI access in CC, no new package, no GD0-D feature. Baseline PR #8 merge `99e767f44e9b271819fbabef92834c0ee51a822f`; C4-B Windows 278/278, three accepted 600-tick workloads, 1000 vehicles p95 Canvas 57.23 ms, p95 SUMO step 69.09 ms, 0% drop. C5 itself requires new acceptance.

## Windows use

From the repository root, `Set-ExecutionPolicy -Scope Process Bypass -Force` if required. Python launcher `py -3.12`, Node/npm, Godot console executable and SUMO installation must already be available in their exact B09 versions. `SUMO_HOME` and `REFLUX_GODOT_CONSOLE` are inherited; `REFLUX_BROWSER` optionally names the Edge/Chrome executable. C5 setup does not download or replace native tools or change system/user execution policy.

| Command | Behaviour |
|---|---|
| `./reflux.ps1 setup` | Create external Python environment, exact B09 pip/npm install and production build; stop managed sessions first |
| `./reflux.ps1 doctor` | Verify native versions, dependency lock, installed packages and production build |
| `./reflux.ps1 simulator` | Managed Godot sandbox, independent, waiting for local Start |
| `./reflux.ps1 center` | Managed FastAPI and isolated Chromium app; no SUMO dependency |
| `./reflux.ps1 start` | Open both; no duplicate service instances |
| `./reflux.ps1 demo` | Open both and start synthetic sandbox through Godot's own local UI action on a NEW simulator instance; use stop first for a fresh demo |
| `./reflux.ps1 status` | Owned processes, Job member count and current backend telemetry state |
| `./reflux.ps1 restart-center` | Restart only FastAPI, keep browser and Simulator alive |
| `./reflux.ps1 stop` | Graceful close of owned windows and services; forced containment cleanup is FAIL, never a clean PASS |
| `./reflux.ps1 test` | Regression, frontend typecheck/build, assets; reports in external home |
| `./reflux.ps1 benchmark` | Accepted C4-B integrated 200/500/1000 (default ports 8766/8767), same gates and bounded environment retry; stop managed sessions first |
| `./reflux.ps1 backup` | Online SQLite backup with integrity, foreign key and SHA-256 checks; never overwrite |
| `./reflux.ps1 diagnose` | Recent bounded text logs, redacted local WebSocket tokens, checksum manifest; review before sharing |

The default state home is `%LOCALAPPDATA%/ReFlux/<repo-path-hash>`. Set `REFLUX_HOME` to an absolute directory outside the repo for persistent custom storage, and use the same value in every terminal. Configuration `config.json` may be copied from `config/runtime.example.json` to that home. Tool paths should be absolute; null inherits environment. Changes to configuration apply to a new supervisor session. Custom ports are for managed runtime only; C4 acceptance uses 8766/8767. No DB, profile, log, environment or virtualenv is committed to Git. Backup restore is tested into a disposable database; destructive in-place restore is intentionally not automated.

## Lifecycle

One external atomic reservation per runtime home. Supervisor has a token-authenticated private loopback control socket; token not printed in status. Each service starts via a two-phase pipe handshake: the Windows venv redirector is bypassed using CPython 3.12 multiprocessing’s technique (base executable with __PYVENV_LAUNCHER__); the actual interpreter is assigned to its explicit Windows Job Object and attests PID, interpreter and prefix before receiving RUN. No target executes before verification. All descendants remain in the Job (no breakaway). Godot receives a cooperative stop-request marker in its unique external session directory; it invokes its existing WebSocket close path, letting Python close TraCI and SUMO. No window/PID enumeration or implicit Job lookup is used. A separate owner-ready marker is written only after Godot applies the map and initial state (demo: running tick >=10). Backend receives stdin shutdown and Chromium uses its existing CDP Browser.close. After grace period the supervisor checks job membership; forced job cleanup is explicitly recorded as non-clean. Do not use process-name kill commands. If an externally killed supervisor leaves an `active` reservation, inspect `reservation.json` and `runs/.../supervisor.log`, verify processes/ports are gone, then move the stale reservation aside manually; no automated deletion based on a guessed PID. If a user closes the browser, backend is reaped; if they close Godot, CC can remain standby/disconnected. `status` may report IDLE while the supervisor still owns a reservation; `stop` releases it. Multiple homes must use distinct ports.

The only product-code deltas are optional managed readiness/shutdown hooks, a local Godot autostart mode, and a production browser readiness mode without the acceptance probe. C4 benchmark and UI paths retain defaults. Browser app profile is isolated; no personal extension or browser profile changes.

## Diagnostics and verification

`verify_c5_runtime.py` uses a disposable external state root (not your persistent registry), a sentinel unrelated process, actual product processes, live SUMO demo, restart backend in the same run, SQLite backup/restore, repeated start/stop and Job active count = 0. The C4-B `--auto-ui` and all three actual benchmark workloads run freshly in addition. No manual visual retest (unchanged visual source). All PASS reports are bound to the candidate manifest and checked before checkpoint; no main merge. Full Windows runtime remains the acceptance authority; Linux CI runs portable unit tests only, not a substitute for Job/GUI/SUMO tests.
