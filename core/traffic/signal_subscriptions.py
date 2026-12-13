"""Exact native TLS values per step, batched TraCI subscriptions. No estimated phase."""

from .model import SignalState


class SignalSubscriptions:
    def __init__(self, trafficlight, tc):
        self.t = trafficlight
        self.ids = tuple(sorted(trafficlight.getIDList()))
        self.fields = (tc.TL_CURRENT_PROGRAM, tc.TL_CURRENT_PHASE, tc.TL_RED_YELLOW_GREEN_STATE)
        for i in self.ids:
            self.t.subscribe(i, self.fields)

    def collect(self):
        rows = self.t.getAllSubscriptionResults() or {}
        result = []
        for i in self.ids:
            row = rows.get(i, {})
            if all(k in row for k in self.fields):
                p, idx, state = (row[k] for k in self.fields)
                if (
                    isinstance(p, str)
                    and type(idx) is int
                    and idx >= 0
                    and isinstance(state, str)
                    and state
                ):
                    result.append(SignalState(i, p, idx, state))
                    continue
            # Missing native subscription row is not fabricated or reused from an old tick.
            result.append(
                SignalState(
                    i, self.t.getProgram(i), self.t.getPhase(i), self.t.getRedYellowGreenState(i)
                )
            )
        return tuple(result)
