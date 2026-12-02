# Data ownership
| Data | Authoritative writer | Consumers |
|---|---|---|
| Network geometry and lane connectivity | versioned SUMO net.xml + validated importer | Godot, Command Center |
| Building footprint | OSM import with provenance | Godot, dashboard |
| Simulation step/run_id, traffic state | Simulator / SUMO | Godot, Command Center |
| Renderer interpolation and camera | Godot | local only |
| Device observed state | Simulator device adapter | Command Center |
| Intent and policy | Command Center | Simulator validation |
| Command execution / safety interlock | Simulator | Command Center |
| Audit history | Command Center SQLite | local UI |
| Schema and immutable map revision | shared versioned contract | both |
S2 replaces simulator-facing connector with a separately validated device gateway; no shared mutable DB. Stale state is explicitly marked, reset invalidates old run IDs.
