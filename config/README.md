# Runtime configuration

Copy `runtime.example.json` to `config.json` in the external `REFLUX_HOME` for Command Center. `scripts/reflux.py` validates observer/center ports and optional `sumo_home`. The web simulator accepts `--data`, `--web`, `--logs`, `--port`, `--observer-port` or `REFLUX_MAP_ROOT`/`REFLUX_WEB_ROOT`; existing REBUILD-B runtime.json remains a compatibility fallback. No Godot executable or engine configuration is required. Runtime data stays outside Git.
