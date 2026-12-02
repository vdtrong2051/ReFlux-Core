# C4-A reference utilization
All new code written independently; no imported assets or third-party source. L4 conceptual review only. Reviewed pinned files through GitHub during C4-A:
- `fastapi/full-stack-fastapi-template@f8c6c147b12bb1c4d3253cc1b06f8b5ef81b10dd backend/app/main.py`: application/router/CORS separation. Destination `cc_backend/api.py`, independently authored factory/lifespan, no template dependencies. Template license not relied upon; no source copied.
- `GitCript1c/Traffic-Light-System@e4ea3a812d94e514e8093a04e1581901ef532cf1 backend/events/event_bus.py`: bounded delivery concept. Destination `simulator_ui/observer.py`, latest-frame only, no priority/event bus code or license reliance. Audit not lossy.
- `TheAndreyZakharov/UrbanFlow-AI@98e8edb13d374202e00a436f01f62141c5526397 server/app/simulation/metrics.py`: count and speed concepts; independent metrics in `cc_backend/telemetry.py`; no estimated congestion/capacity scores. No source copied or license reliance.
- Traffic-viz and SUMO-Web3D: not utilized this checkpoint; no imports. FlowSyncAI deferred.
Tests: `test_c4a_backend.py`, `verify_c4a_live.py`. Existing B09 dependency versions unchanged. No claim of redistribution rights or integration of external code.
