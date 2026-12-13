"""One SUMO subprocess and TraCI connection per engine instance.
Only the owning runtime accesses this adapter. No raw signal write API in C3-A.
"""

import importlib, os, socket, subprocess, sys, math, time
from pathlib import Path
from .model import EngineState, SignalState, VehicleState
from shared.geospatial.coordinates import vector


class SumoInstallation:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.tools = self.home / "tools"
        suffix = ".exe" if os.name == "nt" else ""
        self.sumo = self.home / "bin" / ("sumo" + suffix)
        self.netconvert = self.home / "bin" / ("netconvert" + suffix)
        for f in (
            self.sumo,
            self.netconvert,
            self.tools / "traci/__init__.py",
            self.tools / "sumolib/__init__.py",
        ):
            if not f.is_file():
                raise FileNotFoundError(str(f))

    @classmethod
    def from_environment(cls):
        home = os.environ.get("SUMO_HOME")
        if not home:
            raise RuntimeError("SUMO_HOME must point to validated SUMO 1.28.0 installation")
        return cls(home)

    def api(self):
        if str(self.tools) not in sys.path:
            sys.path.insert(0, str(self.tools))
        traci = importlib.import_module("traci")
        sumolib = importlib.import_module("sumolib")
        for m in (traci, sumolib):
            if not Path(m.__file__).resolve().is_relative_to(self.tools.resolve()):
                raise RuntimeError("TraCI/sumolib must come from SUMO_HOME/tools")
        return traci, importlib.import_module("traci.constants")


class SubscriptionManager:
    def __init__(self, vehicle, tc):
        self.vehicle = vehicle
        self.tc = tc
        self.subscribed = set()
        self.fields = (
            tc.VAR_POSITION3D,
            tc.VAR_SPEED,
            tc.VAR_ANGLE,
            tc.VAR_LANE_ID,
            tc.VAR_TYPE,
            tc.VAR_LENGTH,
        )

    def collect(self):
        active = set(self.vehicle.getIDList())
        self.subscribed.intersection_update(active)
        for vid in sorted(active - self.subscribed):
            self.vehicle.subscribe(vid, self.fields)
            self.subscribed.add(vid)
        data = self.vehicle.getAllSubscriptionResults() or {}
        vehicles = []
        unavailable = []
        t = self.tc
        for vid in sorted(active):
            row = data.get(vid)
            if not row or any(k not in row for k in self.fields):
                unavailable.append(vid)
                continue
            pos = vector(row[t.VAR_POSITION3D], 3, "SUMO position")
            speed = float(row[t.VAR_SPEED])
            angle = float(row[t.VAR_ANGLE])
            length = float(row[t.VAR_LENGTH])
            lane = row[t.VAR_LANE_ID]
            kind = row[t.VAR_TYPE]
            if (
                any(x <= -(2**30) for x in pos)
                or not all(math.isfinite(x) for x in (speed, angle, length))
                or speed < 0
                or length <= 0
                or not lane
                or not kind
            ):
                unavailable.append(vid)
                continue
            vehicles.append(VehicleState(vid, pos, angle % 360, speed, lane, kind, length))
        return tuple(vehicles), tuple(unavailable)


class SumoAdapter:
    def __init__(self, scenario, installation, log_file):
        self.scenario = scenario
        self.installation = installation
        self.log_file = Path(log_file)
        self.proc = None
        self.conn = None
        self.log = None
        self.subs = None
        self.version = None
        self.exit_code = None
        self.forced_shutdown = False
        self.signal_subs = None
        self.event_engine = None
        self.simulation_subs = None
        self.last_step_profile = {}
        self.last_simulation_s = 0.0

    def open(self):
        if self.proc is not None:
            raise RuntimeError("SUMO already opened")
        traci, tc = self.installation.api()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.log = self.log_file.open("w", encoding="utf-8")
        try:
            s = self.scenario
            args = [
                str(self.installation.sumo),
                "-c",
                str(s.config_file),
                "--remote-port",
                str(port),
                "--seed",
                str(s.seed),
                "--step-length",
                str(s.step_ms / 1000),
                "--no-step-log",
                "true",
            ]
            event_plan = None
            if (getattr(s, "demand_profile", None) or "").startswith("c2-"):
                from scripts.compile_events import resolve

                route, event_plan, arm = resolve(s)
                args.extend(
                    [
                        "--route-files",
                        str(route),
                        "--time-to-teleport",
                        str(event_plan["teleport_wait_s"]),
                    ]
                )
            elif getattr(s, "demand_profile", None) is not None:
                from scripts.generate_demand import resolve

                args.extend(["--route-files", str(resolve(s))])
            self.proc = subprocess.Popen(
                args, cwd=s.config_file.parent, stdout=self.log, stderr=subprocess.STDOUT
            )
            self.conn = traci.connect(
                port=port, host="127.0.0.1", numRetries=30, proc=self.proc, waitBetweenRetries=0.25
            )
            self.version = self.conn.getVersion()
            if self.version[0] != 22 or "1.28.0" not in self.version[1]:
                raise RuntimeError(f"SUMO/TraCI version differs from B09: {self.version}")
            self.subs = SubscriptionManager(self.conn.vehicle, tc)
            from .signal_subscriptions import SignalSubscriptions

            self.signal_subs = SignalSubscriptions(self.conn.trafficlight, tc)
            from .simulation_counters import SimulationCounters

            self.simulation_subs = SimulationCounters(self.conn.simulation, tc)
            if event_plan is not None:
                from scripts.compile_events import EventEngine

                self.event_engine = EventEngine(self.conn, event_plan, arm)
            return self._collect(initial=True)
        except BaseException as exc:
            try:
                self.close()
            except Exception as cleanup:
                exc.add_note(f"SUMO cleanup: {cleanup}")
            raise

    def _collect(self, initial=False):
        c = self.conn
        simulation = c.simulation
        t0 = time.perf_counter()
        vehicles, unavailable = self.subs.collect()
        t1 = time.perf_counter()
        signals = (
            self.signal_subs.collect()
            if self.signal_subs is not None
            else tuple(
                SignalState(
                    i,
                    c.trafficlight.getProgram(i),
                    c.trafficlight.getPhase(i),
                    c.trafficlight.getRedYellowGreenState(i),
                )
                for i in sorted(c.trafficlight.getIDList())
            )
        )
        t2 = time.perf_counter()
        if self.simulation_subs is not None:
            seconds, departed, arrived, expected = self.simulation_subs.collect(initial)
        else:
            seconds = simulation.getTime()
            departed = () if initial else tuple(sorted(simulation.getDepartedIDList()))
            arrived = () if initial else tuple(sorted(simulation.getArrivedIDList()))
            expected = simulation.getMinExpectedNumber()
        ms = round(seconds * 1000)
        if not math.isfinite(seconds) or abs(seconds * 1000 - ms) > 1e-4:
            raise RuntimeError("noninteger simulation milliseconds")
        self.last_simulation_s = seconds
        self.last_step_profile.update(
            vehicles_ms=(t1 - t0) * 1000,
            signals_ms=(t2 - t1) * 1000,
            counters_ms=(time.perf_counter() - t2) * 1000,
            counter_fallbacks=self.simulation_subs.fallbacks
            if self.simulation_subs is not None
            else 0,
        )
        return EngineState(ms, vehicles, signals, departed, arrived, unavailable, expected)

    def step(self):
        if self.conn is None:
            raise RuntimeError("SUMO not connected")
        t0 = time.perf_counter()
        if self.event_engine is not None:
            self.event_engine.advance(self.last_simulation_s)
        t1 = time.perf_counter()
        self.conn.simulationStep()
        t2 = time.perf_counter()
        self.last_step_profile = {"event_ms": (t1 - t0) * 1000, "native_step_ms": (t2 - t1) * 1000}
        return self._collect()

    def close(self):
        error = None
        try:
            if self.conn is not None:
                try:
                    self.conn.close(wait=False)
                except Exception as exc:
                    error = exc
        finally:
            self.conn = None
            self.subs = None
            self.signal_subs = None
            self.event_engine = None
            self.simulation_subs = None
            try:
                if self.proc is not None:
                    try:
                        self.proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        self.forced_shutdown = True
                        self.proc.kill()
                        self.proc.wait(timeout=5)
                    self.exit_code = self.proc.returncode
            finally:
                self.proc = None
                if self.log is not None:
                    self.log.close()
                    self.log = None
        if error is not None:
            raise RuntimeError("TraCI close failed") from error
        if self.forced_shutdown or self.exit_code not in (None, 0):
            raise RuntimeError(f"SUMO shutdown not clean: {self.exit_code}")
