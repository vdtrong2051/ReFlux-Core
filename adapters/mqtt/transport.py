"""Transport-neutral MQTT publisher adapter. Inject a broker client in S2/HIL.
Only validated observation messages leave this boundary; no physical actuation.
"""

import json
from shared.contracts.session_v1 import validate_projection


class MqttTransport:
    def __init__(self, publish):
        self._publish = publish

    def publish(self, view: dict):
        row = validate_projection(view, "observation")
        session = row["session"]
        if session["run_id"] is None:
            raise ValueError("NO_RUN")
        topic = f"reflux/s1/{session['session_id']}/{session['run_id']}/observation"
        return self._publish(
            topic, json.dumps(row, allow_nan=False, separators=(",", ":")).encode()
        )
