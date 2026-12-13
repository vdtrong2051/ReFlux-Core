"""SUMO 1.28 simulation subscriptions. Exact current-step counters, no stale cache."""


class SimulationCounters:
    def __init__(self, simulation, tc):
        self.sim = simulation
        self.fields = (
            tc.VAR_TIME,
            tc.VAR_DEPARTED_VEHICLES_IDS,
            tc.VAR_ARRIVED_VEHICLES_IDS,
            tc.VAR_MIN_EXPECTED_VEHICLES,
        )
        self.fallbacks = 0
        simulation.subscribe(self.fields)

    def collect(self, initial=False):
        row = self.sim.getSubscriptionResults()
        t, d, a, n = self.fields
        if row is not None and all(k in row for k in self.fields):
            return (
                row[t],
                () if initial else tuple(sorted(row[d])),
                () if initial else tuple(sorted(row[a])),
                row[n],
            )
        # A missing subscription result is not a valid last-known observation.
        self.fallbacks += 1
        return (
            self.sim.getTime(),
            () if initial else tuple(sorted(self.sim.getDepartedIDList())),
            () if initial else tuple(sorted(self.sim.getArrivedIDList())),
            self.sim.getMinExpectedNumber(),
        )
