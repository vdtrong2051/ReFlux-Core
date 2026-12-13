"""Single worker and latest read-only perception transport. Owner never waits for sensor work.
Only simulator-local callers may inject modeled device faults; no network mutation endpoint.
"""

from dataclasses import dataclass
from threading import Condition, Thread
import asyncio, logging, time
from core.infrastructure.catalog import canonical, need, read_json, UAV
from .station import load_layout, validate_wire, WORKER_KEYS, FAULTS
from .engine import TruthFrame, TruthVehicle

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    status: str
    map_id: str | None = None
    revision: str | None = None
    map_hash: str | None = None
    geometry_hash: str | None = None
    run_id: str | None = None
    tick: int | None = None
    engine: object = None
    notice: tuple | None = None

    @property
    def key(self):
        return (self.map_id, self.revision, self.map_hash, self.geometry_hash, self.run_id)


class SensorWorker:
    def __init__(self, session_id, loader=None):
        self.session_id = session_id
        self.loader = loader or self._load
        self.cv = Condition()
        self.thread = None
        self.closed = False
        self.slot = None
        self.generation = 0
        self.key = None
        self.latest = None
        self.drops = 0
        self.seq = 0
        self.faults = {}
        self.known = {}
        self.last_input = None
        self.last_job = None
        self.fault_version = 0
        self.clients = 0

    @staticmethod
    def _load(job, session):
        from scripts.compile_infrastructure import MAPS, OUT

        key = next((k for k, v in MAPS.items() if v == job.map_id), None)
        if key is None or job.revision != "r2":
            return None
        config = read_json(OUT / (key + ".json"))
        return load_layout(
            dict(
                map_id=job.map_id,
                map_revision=job.revision,
                map_hash=job.map_hash,
                geometry_hash=job.geometry_hash,
                config_hash=config["config_hash"],
                session_id=session,
                run_id=job.run_id,
            )
        )

    def start(self):
        with self.cv:
            if self.thread is not None:
                return
            need(not self.closed, "worker closed")
            self.thread = Thread(target=self._loop, name="reflux-perception", daemon=True)
            self.thread.start()

    def close(self):
        with self.cv:
            self.closed = True
            self.slot = None
            self.latest = None
            self.cv.notify_all()
        if self.thread is not None:
            self.thread.join(10)
            need(not self.thread.is_alive(), "perception worker did not stop")

    def publish(self, job):
        with self.cv:
            if self.closed:
                return
            if job.key != self.key:
                self.key = job.key
                self.generation += 1
                self.latest = None
                self.slot = None
                self.faults = {}
                self.known = {}
                self.last_input = None
            marker = (job.key, job.status, job.tick, self.fault_version)
            if marker == self.last_input:
                return
            self.last_input = marker
            self.last_job = job
            if self.slot is not None:
                self.drops += 1
            self.slot = (self.generation, job, dict(self.faults), self.fault_version)
            self.cv.notify()

    def from_controller(self, controller):
        status = controller.status
        snap = controller.runtime.snapshot
        if status not in ("RUNNING", "PAUSED") or snap is None:
            self.publish(Job(status))
            return
        s = snap.session
        enc = controller.encoder
        # O(1) immutable reference handoff. TruthVehicle conversion belongs to worker.
        # Explicit modeled scenario announcement only, no raw lane or vehicle truth.
        event = getattr(controller.runtime.engine, "event_engine", None)
        notice = (
            (event.plan["case"], event.phase)
            if event is not None and event.arm == "event" and event.phase in ("ACTIVE", "RESTORED")
            else None
        )
        self.publish(
            Job(
                status,
                s.map_id,
                s.map_revision,
                enc.map_hash,
                enc.geometry_hash,
                s.run_id,
                s.tick,
                snap.engine,
                notice,
            )
        )

    def set_fault(self, device_id, fault):
        """Simulator-local test/event adapter; recovery waits for a new sensor window.
        No transport/API command can call this. Clear uses RECOVERING only for cameras/stations.
        """
        with self.cv:
            need(
                device_id in self.known
                and self.known[device_id]["subtype"] not in UAV
                and self.known[device_id]["subtype"] != "IOC",
                "invalid fault target",
            )
            need(fault in ("LINK_OFFLINE", "HARDWARE_FAULT", None), "invalid fault")
            if fault is None:
                need(device_id in self.faults, "not faulted")
                if self.known[device_id]["subtype"] in ("CCTV_CAMERA", "EDGE_STATION"):
                    self.faults[device_id] = "RECOVERING"
                else:
                    self.faults.pop(device_id, None)
            else:
                self.faults[device_id] = fault
            self.fault_version += 1
            self.latest = None
            if self.last_job:
                self.slot = (self.generation, self.last_job, dict(self.faults), self.fault_version)
                self.cv.notify()

    def _wire(self, job, layout, engine, packets, faults, processing_us):
        self.seq += 1
        stats = {k: 0 for k in WORKER_KEYS}
        stats["mailbox_drops"] = self.drops
        stats["processing_us"] = processing_us
        if engine:
            stats.update(engine.stats)
        if layout is None:
            return dict(
                schema_version=1,
                kind="perception_latest",
                session_id=self.session_id,
                seq=self.seq,
                status=job.status if job.status not in ("RUNNING", "PAUSED") else "UNSUPPORTED",
                identity=None,
                tick=None,
                profile_hash=None,
                packets=[],
                faults={},
                tls={},
                vms={},
                worker=stats,
            )
        sigs = {s.signal_id: s for s in job.engine.signals}
        tls = {}
        vms = {}
        for did, d in layout.devices.items():
            if did in faults or d["parent_id"] in faults or not d["config_enabled"]:
                continue
            if d["subtype"] == "TRAFFIC_LIGHT" and d["native_tls_id"] in sigs:
                s = sigs[d["native_tls_id"]]
                tls[did] = dict(
                    native_tls_id=s.signal_id,
                    phase_index=s.phase_index,
                    state=s.state,
                    sample_tick=job.tick,
                )
            if d["subtype"] == "VARIABLE_MESSAGE_SIGN":
                vms[did] = dict(
                    desired_version=0,
                    observed_version=0,
                    observed_message="",
                    ack_status="CONFIRMED",
                    provenance="MODELED_SIMULATOR_READBACK",
                )
        wire = dict(
            schema_version=1,
            kind="perception_latest",
            session_id=self.session_id,
            seq=self.seq,
            status=job.status,
            identity=layout.identity,
            tick=job.tick,
            profile_hash=layout.profile_hash,
            packets=[packets[k] for k in sorted(packets)],
            faults=faults,
            tls=tls,
            vms=vms,
            worker=stats,
        )
        if job.notice is not None:
            wire["road_notice"] = dict(
                source="MODELED_SCENARIO_NOTICE", case=job.notice[0], phase=job.notice[1]
            )
        return wire

    def _loop(self):
        generation = -1
        layout = engine = None
        packets = {}
        prior = {}
        cutoffs = {}
        failed = False
        last_wire_tick = None
        last_status = None
        last_notice = None
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.closed or self.slot is not None)
                if self.closed:
                    return
                gen, job, faults, fv = self.slot
                self.slot = None
                # A queued job may predate an internal RECOVERING -> online transition.
                if gen == self.generation and fv == self.fault_version:
                    faults = dict(self.faults)
            t = time.perf_counter_ns()
            try:
                new = gen != generation
                if new:
                    generation = gen
                    layout = engine = None
                    packets = {}
                    prior = {}
                    cutoffs = {}
                    failed = False
                    last_wire_tick = None
                    last_status = None
                    if job.status in ("RUNNING", "PAUSED"):
                        loaded = self.loader(job, self.session_id)
                        if loaded is not None:
                            layout, engine = loaded
                if failed:
                    continue
                emit = (
                    new or job.status != last_status or faults != prior or job.notice != last_notice
                )
                if layout:
                    for cid, c in layout.cameras.items():
                        if faults.get(cid) != prior.get(cid) or faults.get(
                            c.station_id
                        ) != prior.get(c.station_id):
                            packets.pop(cid, None)
                            cutoffs[cid] = job.tick
                    # Recovering camera/station stays unavailable until all affected cameras have fresh samples.
                    if job.engine.unavailable:
                        packets.clear()
                        emit = True
                    elif job.tick > engine.last:
                        fresh = engine.ingest(
                            TruthFrame(
                                job.tick,
                                tuple(TruthVehicle.from_native(v) for v in job.engine.vehicles),
                            ),
                            wall_ms=time.time_ns() // 1_000_000,
                        )
                        for p in fresh:
                            cid = p["device_id"]
                            c = layout.cameras[cid]
                            blocked = [faults.get(cid), faults.get(c.station_id)]
                            if any(x in ("LINK_OFFLINE", "HARDWARE_FAULT") for x in blocked) or p[
                                "sample_tick"
                            ] <= cutoffs.get(cid, -1):
                                continue
                            packets[cid] = p
                            emit = True
                    for did, f in list(faults.items()):
                        if f != "RECOVERING":
                            continue
                        affected = [
                            cid
                            for cid, c in layout.cameras.items()
                            if (cid == did or c.station_id == did)
                            and faults.get(cid) not in ("LINK_OFFLINE", "HARDWARE_FAULT")
                            and faults.get(c.station_id) not in ("LINK_OFFLINE", "HARDWARE_FAULT")
                        ]
                        if affected and all(cid in packets for cid in affected):
                            faults.pop(did)
                            emit = True
                    # Keep pending recovery samples private, and publish only after all required samples exist.
                    public = {
                        cid: p
                        for cid, p in packets.items()
                        if cid not in faults and layout.cameras[cid].station_id not in faults
                    }
                    if last_wire_tick is None or job.tick - last_wire_tick >= 5:
                        emit = True
                else:
                    public = {}
                if not emit:
                    continue
                wire = self._wire(
                    job, layout, engine, public, faults, (time.perf_counter_ns() - t) // 1000
                )
                validate_wire(wire)
                raw = canonical(wire)
                with self.cv:
                    if self.closed:
                        return
                    if gen != self.generation or fv != self.fault_version:
                        prior = dict(faults)
                        continue
                    self.faults = dict(faults)
                    self.known = {} if layout is None else layout.devices
                    self.latest = raw
                last_wire_tick = job.tick
                last_status = job.status
                last_notice = job.notice
                prior = dict(faults)
            except Exception:
                LOG.exception("perception worker failed; owner unaffected")
                failed = True
                wire = self._wire(Job("ERROR"), None, None, {}, {}, 0)
                with self.cv:
                    if gen == self.generation and not self.closed:
                        self.latest = canonical(wire)

    async def handler(self, ws):
        if ws.request.headers.get("Origin") is not None or self.clients >= 4:
            await ws.close(1008, "local read-only perception")
            return
        self.clients += 1

        async def reject():
            async for _ in ws:
                await ws.close(1008, "read-only")
                return

        reader = asyncio.create_task(reject())
        generation = self.generation
        try:
            while not reader.done():
                if generation != self.generation:
                    await ws.close(1012, "run changed")
                    return
                raw = self.latest
                if raw is not None:
                    await asyncio.wait_for(ws.send(raw), 1)
                await asyncio.sleep(0.25)
        except (Exception, asyncio.CancelledError):
            pass
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            self.clients -= 1
