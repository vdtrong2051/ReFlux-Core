/**
 * OC-06E.1 — Operational 2D GIS Renderer for Command Center Overview.
 * Uses two HTML5 Canvas layers (`base` cached per camera/revision/static layers, `dyn` for live telemetry).
 * Zero geometry reloads on telemetry ticks. Equirectangular local-metric projection around map origin.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent, WheelEvent as ReactWheelEvent } from 'react';
import type { SignalStateV2, UavStateV2, VehiclePoseV2 } from '../../../../shared/contracts/session_v1';
import { Icon } from '../../../../shared/ui/icons';

export interface GisDevice {
  device_id: string;
  device_type: string;
  legacy_subtype: string;
  display_name: string;
  station_id: string | null;
  cluster_id: string | null;
  lon: number;
  lat: number;
  z: number;
  operational_state: string;
  provenance: string;
}

export interface GisSignalController {
  tls_id: string;
  lon: number;
  lat: number;
  heads: number;
}

export interface GisOverviewPayload {
  schema_version: number;
  map_key: string;
  native_revision: string;
  scene_revision: string;
  profile: string | null;
  event_arm: string | null;
  bounds: { minLon: number; maxLon: number; minLat: number; maxLat: number };
  origin: { lon: number; lat: number };
  lines: Array<[number, Array<[number, number]>]>;
  lines_total_in_source: number;
  junctions: Array<[string, number, number, string]>;
  signal_controllers: GisSignalController[];
  devices: GisDevice[];
  clusters: Array<Record<string, unknown>>;
  service_links_count: number;
  event_plan: {
    case?: string;
    start_s?: number;
    end_s?: number;
    affected_lanes: string[];
    polylines: Array<Array<[number, number]>>;
  } | null;
}

export interface GisLayers {
  roads: boolean;
  junctions: boolean;
  vehicles: boolean;
  signals: boolean;
  cameras: boolean;
  sensors: boolean;
  stations: boolean;
  vms: boolean;
  comms: boolean;
  uavs: boolean;
  docks: boolean;
  clusters: boolean;
  events: boolean;
}

export const INITIAL_GIS_LAYERS: GisLayers = {
  roads: true,
  junctions: true,
  vehicles: true,
  signals: true,
  cameras: true,
  sensors: true,
  stations: true,
  vms: true,
  comms: true,
  uavs: true,
  docks: true,
  clusters: true,
  events: true,
};

export type GisSelection =
  | { kind: 'vehicle'; id: string }
  | { kind: 'uav'; id: string }
  | { kind: 'signal'; id: string }
  | { kind: 'device'; id: string }
  | { kind: 'junction'; id: string };

interface Cam {
  x: number;
  y: number;
  scale: number; // px per meter
}

const VEH_COLORS: Record<string, string> = {
  car: '#2563EB',
  passenger: '#2563EB',
  motorcycle: '#0F766E',
  moped: '#0F766E',
  truck: '#B45309',
  delivery: '#B45309',
  bus: '#7C3AED',
};

function project(lon: number, lat: number, origin: { lon: number; lat: number }): [number, number] {
  const rad = (origin.lat * Math.PI) / 180;
  const x = (lon - origin.lon) * 111320 * Math.cos(rad);
  const y = (lat - origin.lat) * 110540;
  return [x, y];
}

function toScreen(wx: number, wy: number, cam: Cam, w: number, h: number): [number, number] {
  return [(wx - cam.x) * cam.scale + w / 2, -(wy - cam.y) * cam.scale + h / 2];
}

function toWorld(sx: number, sy: number, cam: Cam, w: number, h: number): [number, number] {
  return [(sx - w / 2) / cam.scale + cam.x, -(sy - h / 2) / cam.scale + cam.y];
}

function dominantSignalColor(state?: string): string {
  if (!state) return '#64748B';
  if (state.includes('G')) return '#16A34A';
  if (state.includes('g')) return '#22C55E';
  if (state.includes('y') || state.includes('Y')) return '#D97706';
  if (state.includes('r')) return '#DC2626';
  return '#64748B';
}

function normalizeDeviceGroup(dev: GisDevice): keyof GisLayers | null {
  const t = `${dev.device_type} ${dev.legacy_subtype}`.toUpperCase();
  if (t.includes('IOC') || t.includes('GUARD_STATION') || t.includes('EDGE_STATION')) return 'stations';
  if (t.includes('DOCK')) return 'docks';
  if (t.includes('UAV')) return 'uavs';
  if (t.includes('CAMERA') || t.includes('CCTV') || t.includes('RGBD')) return 'cameras';
  if (t.includes('SENSOR') || t.includes('DETECTOR')) return 'sensors';
  if (t.includes('VMS') || t.includes('VARIABLE_MESSAGE') || t.includes('DIRECTIONAL')) return 'vms';
  if (t.includes('COMM') || t.includes('CABINET')) return 'comms';
  if (t.includes('SIGNAL') || t.includes('TRAFFIC_LIGHT')) return 'signals';
  return null;
}

function deviceColor(group: keyof GisLayers | null, isCmd = false): string {
  if (group === 'stations') return isCmd ? '#172B4D' : '#0F766E';
  if (group === 'cameras') return '#0284C7';
  if (group === 'sensors') return '#0891B2';
  if (group === 'vms') return '#7C3AED';
  if (group === 'comms') return '#475569';
  if (group === 'docks') return '#0D9488';
  if (group === 'uavs') return isCmd ? '#DC2626' : '#EA580C';
  return '#64748B';
}

export function OverviewGis({
  gis,
  vehicles,
  signals,
  uavs,
  layers,
  selection,
  onSelect,
  follow,
  vehicleFilter,
  focusTrigger,
  liveFresh,
  eventPhase,
  loading,
}: {
  gis: GisOverviewPayload | null;
  vehicles: Map<string, VehiclePoseV2>;
  signals: Map<string, SignalStateV2>;
  uavs: Map<string, UavStateV2>;
  layers: GisLayers;
  selection: GisSelection | null;
  onSelect: (s: GisSelection | null) => void;
  follow: boolean;
  vehicleFilter: string;
  focusTrigger: number;
  liveFresh: boolean;
  eventPhase: string | null;
  loading: boolean;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const baseRef = useRef<HTMLCanvasElement>(null);
  const dynRef = useRef<HTMLCanvasElement>(null);
  const sizeRef = useRef({ w: 1, h: 1, dpr: 1 });
  const camRef = useRef<Cam>({ x: 0, y: 0, scale: 0.25 });
  const dragRef = useRef<{ x: number; y: number; cam: Cam; moved: boolean } | null>(null);
  const dirtyRef = useRef(true);
  const [scaleText, setScaleText] = useState('—');

  // Pre-project static geometry ONCE per gis payload (never on telemetry ticks!)
  const projected = useMemo(() => {
    if (!gis) return null;
    const o = gis.origin;
    const major = new Path2D();
    const minor = new Path2D();
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const [lvl, pts] of gis.lines) {
      if (pts.length < 2) continue;
      const target = lvl <= 2 ? major : minor;
      for (let i = 0; i < pts.length; i++) {
        const [wx, wy] = project(pts[i][0], pts[i][1], o);
        if (i === 0) target.moveTo(wx, wy);
        else target.lineTo(wx, wy);
        if (wx < minX) minX = wx;
        if (wx > maxX) maxX = wx;
        if (wy < minY) minY = wy;
        if (wy > maxY) maxY = wy;
      }
    }
    const junctions = gis.junctions.map(([id, lon, lat, type]) => {
      const [wx, wy] = project(lon, lat, o);
      return { id, wx, wy, type };
    });
    const controllers = gis.signal_controllers.map((c) => {
      const [wx, wy] = project(c.lon, c.lat, o);
      return { ...c, wx, wy };
    });
    const devices = gis.devices.map((d) => {
      const [wx, wy] = project(d.lon, d.lat, o);
      return { ...d, wx, wy, group: normalizeDeviceGroup(d) };
    });
    const eventLines = (gis.event_plan?.polylines ?? []).map((pl) =>
      pl.map(([lon, lat]) => project(lon, lat, o)),
    );
    if (!Number.isFinite(minX)) {
      const a = project(gis.bounds.minLon, gis.bounds.minLat, o);
      const b = project(gis.bounds.maxLon, gis.bounds.maxLat, o);
      minX = a[0]; minY = a[1]; maxX = b[0]; maxY = b[1];
    }
    return { origin: o, major, minor, junctions, controllers, devices, eventLines, minX, maxX, minY, maxY };
  }, [gis]);

  const stateRef = useRef({ projected, layers, selection, vehicles, signals, uavs, follow, vehicleFilter, liveFresh, eventPhase });
  stateRef.current = { projected, layers, selection, vehicles, signals, uavs, follow, vehicleFilter, liveFresh, eventPhase };

  const updateScaleLabel = () => {
    const meters = Math.max(1, Math.round(100 / Math.max(0.005, camRef.current.scale)));
    setScaleText(meters >= 1000 ? `${(meters / 1000).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} km / 100 px` : `${meters} m / 100 px`);
  };

  const fitMap = () => {
    const pr = stateRef.current.projected;
    const { w, h } = sizeRef.current;
    if (!pr) return;
    const dx = Math.max(100, pr.maxX - pr.minX);
    const dy = Math.max(100, pr.maxY - pr.minY);
    const scale = Math.max(0.02, Math.min(12, (Math.max(120, w - 56)) / dx, (Math.max(120, h - 56)) / dy));
    camRef.current = { x: (pr.minX + pr.maxX) / 2, y: (pr.minY + pr.maxY) / 2, scale };
    dirtyRef.current = true;
    updateScaleLabel();
  };

  useEffect(() => {
    fitMap();
  }, [projected]);

  useEffect(() => {
    dirtyRef.current = true;
  }, [layers, selection, eventPhase]);

  useEffect(() => {
    if (!focusTrigger || !selection || !projected) return;
    let target: [number, number] | null = null;
    if (selection.kind === 'vehicle') {
      const v = vehicles.get(selection.id);
      if (v?.position) target = project(v.position[0], v.position[1], projected.origin);
    } else if (selection.kind === 'uav') {
      const u = uavs.get(selection.id);
      if (u?.position) target = project(u.position[0], u.position[1], projected.origin);
    } else if (selection.kind === 'signal') {
      const c = projected.controllers.find((x) => x.tls_id === selection.id);
      if (c) target = [c.wx, c.wy];
    } else if (selection.kind === 'junction') {
      const j = projected.junctions.find((x) => x.id === selection.id);
      if (j) target = [j.wx, j.wy];
    } else if (selection.kind === 'device') {
      const d = projected.devices.find((x) => x.device_id === selection.id);
      if (d) target = [d.wx, d.wy];
    }
    if (target) {
      camRef.current = { x: target[0], y: target[1], scale: Math.max(0.9, camRef.current.scale) };
      dirtyRef.current = true;
      updateScaleLabel();
    }
  }, [focusTrigger]);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      sizeRef.current = { w: Math.max(1, r.width), h: Math.max(1, r.height), dpr };
      for (const c of [baseRef.current, dynRef.current]) {
        if (!c) continue;
        const pw = Math.round(sizeRef.current.w * dpr);
        const ph = Math.round(sizeRef.current.h * dpr);
        if (c.width !== pw) c.width = pw;
        if (c.height !== ph) c.height = ph;
      }
      fitMap();
    });
    ro.observe(el);

    let raf = 0;
    let lastDynKey = '';
    const render = () => {
      raf = requestAnimationFrame(render);
      const b = baseRef.current;
      const d = dynRef.current;
      if (!b || !d) return;
      const st = stateRef.current;
      const { w, h, dpr } = sizeRef.current;
      const cam = camRef.current;
      const pr = st.projected;

      // Optional follow selected vehicle/UAV
      if (st.follow && st.liveFresh && pr && st.selection) {
        let gp: [number, number, number] | undefined;
        if (st.selection.kind === 'vehicle') gp = st.vehicles.get(st.selection.id)?.position;
        if (st.selection.kind === 'uav') gp = st.uavs.get(st.selection.id)?.position;
        if (gp) {
          const [wx, wy] = project(gp[0], gp[1], pr.origin);
          if (Math.hypot(wx - cam.x, wy - cam.y) > 0.5) {
            cam.x = wx;
            cam.y = wy;
            dirtyRef.current = true;
          }
        }
      }

      if (dirtyRef.current) {
        const ctx = b.getContext('2d');
        if (ctx) {
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          ctx.fillStyle = '#EDF2F7';
          ctx.fillRect(0, 0, w, h);

          // Subtle metric grid
          ctx.strokeStyle = '#DCE4EE';
          ctx.lineWidth = 1;
          ctx.beginPath();
          for (let gx = 0; gx < w; gx += 64) { ctx.moveTo(gx, 0); ctx.lineTo(gx, h); }
          for (let gy = 0; gy < h; gy += 64) { ctx.moveTo(0, gy); ctx.lineTo(w, gy); }
          ctx.stroke();

          if (pr) {
            if (st.layers.roads) {
              ctx.save();
              ctx.setTransform(
                dpr * cam.scale,
                0,
                0,
                -dpr * cam.scale,
                dpr * (w / 2 - cam.x * cam.scale),
                dpr * (h / 2 + cam.y * cam.scale),
              );
              ctx.lineCap = 'round';
              ctx.lineJoin = 'round';
              ctx.strokeStyle = '#B8C4D4';
              ctx.lineWidth = Math.max(1.0 / cam.scale, 1.5);
              ctx.stroke(pr.minor);
              ctx.strokeStyle = '#475569';
              ctx.lineWidth = Math.max(2.2 / cam.scale, 3.4);
              ctx.stroke(pr.major);
              ctx.strokeStyle = '#FFFFFF';
              ctx.lineWidth = Math.max(1.0 / cam.scale, 1.7);
              ctx.stroke(pr.major);
              ctx.restore();
            }

            if (st.layers.events && pr.eventLines.length > 0) {
              const evColor = st.eventPhase === 'ACTIVE' ? '#DC2626' : st.eventPhase === 'RESTORED' ? '#16A34A' : '#D97706';
              ctx.strokeStyle = evColor;
              ctx.lineWidth = 4;
              ctx.lineCap = 'round';
              ctx.beginPath();
              for (const pl of pr.eventLines) {
                for (let i = 0; i < pl.length; i++) {
                  const [sx, sy] = toScreen(pl[i][0], pl[i][1], cam, w, h);
                  if (i === 0) ctx.moveTo(sx, sy);
                  else ctx.lineTo(sx, sy);
                }
              }
              ctx.stroke();
            }

            if (st.layers.junctions && cam.scale >= 0.14) {
              ctx.fillStyle = '#94A3B8';
              const r = cam.scale > 0.6 ? 2.0 : 1.3;
              ctx.beginPath();
              for (const j of pr.junctions) {
                const [sx, sy] = toScreen(j.wx, j.wy, cam, w, h);
                if (sx < -8 || sy < -8 || sx > w + 8 || sy > h + 8) continue;
                ctx.moveTo(sx + r, sy);
                ctx.arc(sx, sy, r, 0, Math.PI * 2);
              }
              ctx.fill();
              if (st.selection?.kind === 'junction') {
                const selJ = pr.junctions.find((x) => x.id === st.selection?.id);
                if (selJ) {
                  const [sx, sy] = toScreen(selJ.wx, selJ.wy, cam, w, h);
                  ctx.strokeStyle = '#2563EB';
                  ctx.lineWidth = 2.5;
                  ctx.beginPath();
                  ctx.arc(sx, sy, 8, 0, Math.PI * 2);
                  ctx.stroke();
                }
              }
            }

            // Static configured infrastructure devices (always visible in READY state!)
            const labelRects: Array<[number, number, number, number]> = [];
            const tryPlaceLabel = (
              c: CanvasRenderingContext2D,
              text: string,
              x: number,
              y: number,
              force = false,
            ) => {
              c.font = '600 11px "Segoe UI", sans-serif';
              const tw = Math.ceil(c.measureText(text).width);
              const th = 14;
              const rx = x - 2;
              const ry = y - 11;
              if (!force) {
                for (const [ox, oy, ow, oh] of labelRects) {
                  if (rx < ox + ow + 3 && rx + tw + 4 > ox && ry < oy + oh + 2 && ry + th > oy) {
                    return;
                  }
                }
              }
              labelRects.push([rx, ry, tw + 4, th]);
              c.fillStyle = 'rgba(255, 255, 255, 0.88)';
              c.fillRect(rx, ry, tw + 4, th);
              c.fillStyle = '#0F172A';
              c.fillText(text, x, y);
            };
            const deferredLabels: Array<{ text: string; x: number; y: number; force: boolean }> = [];
            for (const dv of pr.devices) {
              if (!dv.group || dv.group === 'signals' || dv.group === 'uavs') continue;
              if (!st.layers[dv.group]) continue;
              const [sx, sy] = toScreen(dv.wx, dv.wy, cam, w, h);
              if (sx < -16 || sy < -16 || sx > w + 16 || sy > h + 16) continue;
              const isSelected = st.selection?.kind === 'device' && st.selection.id === dv.device_id;
              const isIoc = dv.device_type.toUpperCase().includes('IOC');
              const sz = isIoc ? 7 : dv.group === 'stations' ? 6 : 4;
              ctx.fillStyle = deviceColor(dv.group, isIoc);
              ctx.strokeStyle = isSelected ? '#2563EB' : '#FFFFFF';
              ctx.lineWidth = isSelected ? 2.5 : 1.2;
              if (dv.group === 'stations') {
                ctx.fillRect(sx - sz, sy - sz, sz * 2, sz * 2);
                ctx.strokeRect(sx - sz, sy - sz, sz * 2, sz * 2);
              } else {
                ctx.beginPath();
                ctx.arc(sx, sy, sz, 0, Math.PI * 2);
                ctx.fill();
                ctx.stroke();
              }
              if (isSelected) {
                deferredLabels.unshift({ text: dv.display_name || dv.device_id, x: sx + sz + 5, y: sy + 4, force: true });
              } else if (dv.group === 'stations' && cam.scale >= 0.14) {
                deferredLabels.push({ text: dv.display_name || dv.device_id, x: sx + sz + 5, y: sy + 4, force: false });
              }
            }
            for (const lbl of deferredLabels) {
              tryPlaceLabel(ctx, lbl.text, lbl.x, lbl.y, lbl.force);
            }
          }
        }
        dirtyRef.current = false;
      }

      // Dynamic canvas (vehicles, live signal states, live/configured UAVs)
      const dynKey = `${w}|${h}|${dpr}|${cam.x.toFixed(1)}|${cam.y.toFixed(1)}|${cam.scale.toFixed(4)}|${st.layers.vehicles}|${st.layers.signals}|${st.layers.uavs}|${st.vehicleFilter}|${st.liveFresh}|${st.selection?.kind}:${st.selection?.id}|${st.vehicles.size}|${st.signals.size}|${st.uavs.size}|${Array.from(st.vehicles.values())[0]?.position?.join(',') ?? ''}`;
      if (dynKey !== lastDynKey) {
        lastDynKey = dynKey;
        const dctx = d.getContext('2d');
        if (dctx) {
          dctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          dctx.clearRect(0, 0, w, h);
          if (pr) {
            // Signal controllers (always visible; colored by live SUMO state when fresh!)
            if (st.layers.signals) {
              const r = Math.max(2.5, Math.min(5.5, cam.scale * 4));
              for (const c of pr.controllers) {
                const [sx, sy] = toScreen(c.wx, c.wy, cam, w, h);
                if (sx < -12 || sy < -12 || sx > w + 12 || sy > h + 12) continue;
                const liveSig = st.liveFresh ? st.signals.get(c.tls_id) : undefined;
                dctx.fillStyle = dominantSignalColor(liveSig?.state);
                dctx.beginPath();
                dctx.arc(sx, sy, r, 0, Math.PI * 2);
                dctx.fill();
                const isSel = st.selection?.kind === 'signal' && st.selection.id === c.tls_id;
                dctx.strokeStyle = isSel ? '#172B4D' : '#FFFFFF';
                dctx.lineWidth = isSel ? 2.2 : 0.9;
                dctx.stroke();
              }
            }

            // Vehicles (live authoritative only!)
            if (st.layers.vehicles && st.liveFresh) {
              const byColor = new Map<string, Path2D>();
              for (const v of st.vehicles.values()) {
                if (!v.position) continue;
                if (st.vehicleFilter !== 'all' && v.type_id !== st.vehicleFilter) continue;
                const [wx, wy] = project(v.position[0], v.position[1], pr.origin);
                const [sx, sy] = toScreen(wx, wy, cam, w, h);
                if (sx < -12 || sy < -12 || sx > w + 12 || sy > h + 12) continue;
                const col = VEH_COLORS[v.type_id] ?? '#475569';
                let p = byColor.get(col);
                if (!p) { p = new Path2D(); byColor.set(col, p); }
                const vr = Math.max(2.5, Math.min(5.5, cam.scale * 3.5));
                p.moveTo(sx + vr, sy);
                p.arc(sx, sy, vr, 0, Math.PI * 2);
                if (st.selection?.kind === 'vehicle' && st.selection.id === v.vehicle_id) {
                  dctx.strokeStyle = '#172B4D';
                  dctx.lineWidth = 2.2;
                  dctx.beginPath();
                  dctx.arc(sx, sy, vr + 4, 0, Math.PI * 2);
                  dctx.stroke();
                }
              }
              for (const [col, p] of byColor) {
                dctx.fillStyle = col;
                dctx.fill(p);
              }
            }

            // UAVs: live WS v2 if present, else static configured UAVs so READY state shows fleet!
            if (st.layers.uavs) {
              const uavLabelRects: Array<[number, number, number, number]> = [];
              // Reserve space for already-selected static device label so UAV labels don't collide with it
              if (st.selection?.kind === 'device') {
                const sd = pr.devices.find((x) => x.device_id === st.selection?.id);
                if (sd) {
                  const [ssx, ssy] = toScreen(sd.wx, sd.wy, cam, w, h);
                  uavLabelRects.push([ssx + 4, ssy - 10, 150, 18]);
                }
              }
              const drawUav = (id: string, role: string, wx: number, wy: number, active: boolean) => {
                const [sx, sy] = toScreen(wx, wy, cam, w, h);
                if (sx < -16 || sy < -16 || sx > w + 16 || sy > h + 16) return;
                const isCmd = role.toUpperCase().includes('COMMAND');
                const isSel = (st.selection?.kind === 'uav' || st.selection?.kind === 'device') && st.selection.id === id;
                const sz = isCmd ? 7 : 5.5;
                dctx.fillStyle = isCmd ? '#DC2626' : '#EA580C';
                dctx.strokeStyle = isSel ? '#172B4D' : '#FFFFFF';
                dctx.lineWidth = isSel ? 2.4 : 1.3;
                dctx.beginPath();
                dctx.moveTo(sx, sy - sz);
                dctx.lineTo(sx + sz, sy);
                dctx.lineTo(sx, sy + sz);
                dctx.lineTo(sx - sz, sy);
                dctx.closePath();
                dctx.fill();
                dctx.stroke();
                if (active) {
                  dctx.strokeStyle = isCmd ? 'rgba(220,38,38,0.45)' : 'rgba(234,88,12,0.45)';
                  dctx.lineWidth = 1.5;
                  dctx.beginPath();
                  dctx.arc(sx, sy, sz + 5, 0, Math.PI * 2);
                  dctx.stroke();
                }
                if (isSel || cam.scale >= 0.45) {
                  dctx.font = '600 11px "Segoe UI", sans-serif';
                  const tw = Math.ceil(dctx.measureText(id).width);
                  const lx = sx + sz + 5;
                  const ly = sy + 4;
                  const rx = lx - 2;
                  const ry = ly - 11;
                  const overlaps = !isSel && uavLabelRects.some(
                    ([ox, oy, ow, oh]) => rx < ox + ow + 3 && rx + tw + 4 > ox && ry < oy + oh + 2 && ry + 14 > oy,
                  );
                  if (!overlaps) {
                    uavLabelRects.push([rx, ry, tw + 4, 14]);
                    dctx.fillStyle = 'rgba(255, 255, 255, 0.88)';
                    dctx.fillRect(rx, ry, tw + 4, 14);
                    dctx.fillStyle = '#0F172A';
                    dctx.fillText(id, lx, ly);
                  }
                }
              };

              if (st.uavs.size > 0) {
                for (const u of st.uavs.values()) {
                  if (!u.position) continue;
                  const [wx, wy] = project(u.position[0], u.position[1], pr.origin);
                  drawUav(u.uav_id, String(u.role), wx, wy, ['TAKEOFF', 'TRANSIT', 'ON_MISSION', 'RETURNING', 'LANDING'].includes(u.state));
                }
              } else {
                for (const dv of pr.devices) {
                  if (dv.group !== 'uavs') continue;
                  drawUav(dv.device_id, dv.device_type + ' ' + dv.legacy_subtype, dv.wx, dv.wy, false);
                }
              }
            }
          }
        }
      }
    };
    raf = requestAnimationFrame(render);
    return () => { ro.disconnect(); cancelAnimationFrame(raf); };
  }, []);

  const pointerPos = (e: { clientX: number; clientY: number }): [number, number] => {
    const r = hostRef.current!.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };

  const handleDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0 && e.button !== 1) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const [x, y] = pointerPos(e);
    dragRef.current = { x, y, cam: { ...camRef.current }, moved: false };
  };

  const handleMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const dg = dragRef.current;
    if (!dg) return;
    const [x, y] = pointerPos(e);
    if (Math.hypot(x - dg.x, y - dg.y) > 4) dg.moved = true;
    if (dg.moved) {
      camRef.current = {
        ...dg.cam,
        x: dg.cam.x - (x - dg.x) / dg.cam.scale,
        y: dg.cam.y + (y - dg.y) / dg.cam.scale,
      };
      dirtyRef.current = true;
    }
  };

  const handleUp = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const dg = dragRef.current;
    dragRef.current = null;
    if (!dg || dg.moved || !projected) return;
    const [px, py] = pointerPos(e);
    const { w, h } = sizeRef.current;
    const cam = camRef.current;
    let best: GisSelection | null = null;
    let bestD = 12;
    const test = (wx: number, wy: number, sel: GisSelection) => {
      const [sx, sy] = toScreen(wx, wy, cam, w, h);
      const dist = Math.hypot(px - sx, py - sy);
      if (dist < bestD) { bestD = dist; best = sel; }
    };

    if (layers.vehicles && liveFresh) {
      for (const v of vehicles.values()) {
        if (!v.position || (vehicleFilter !== 'all' && v.type_id !== vehicleFilter)) continue;
        const [wx, wy] = project(v.position[0], v.position[1], projected.origin);
        test(wx, wy, { kind: 'vehicle', id: v.vehicle_id });
      }
    }
    if (layers.uavs) {
      if (uavs.size > 0) {
        for (const u of uavs.values()) {
          if (!u.position) continue;
          const [wx, wy] = project(u.position[0], u.position[1], projected.origin);
          test(wx, wy, { kind: 'uav', id: u.uav_id });
        }
      } else {
        for (const dv of projected.devices) {
          if (dv.group === 'uavs') test(dv.wx, dv.wy, { kind: 'device', id: dv.device_id });
        }
      }
    }
    for (const dv of projected.devices) {
      if (!dv.group || dv.group === 'signals' || dv.group === 'uavs' || !layers[dv.group]) continue;
      test(dv.wx, dv.wy, { kind: 'device', id: dv.device_id });
    }
    if (layers.signals) {
      for (const c of projected.controllers) {
        test(c.wx, c.wy, { kind: 'signal', id: c.tls_id });
      }
    }
    if (!best && layers.junctions && cam.scale >= 0.14) {
      for (const j of projected.junctions) test(j.wx, j.wy, { kind: 'junction', id: j.id });
    }
    onSelect(best);
  };

  const handleWheel = (e: ReactWheelEvent<HTMLCanvasElement>) => {
    const [sx, sy] = pointerPos(e);
    const { w, h } = sizeRef.current;
    const factor = Math.exp(-e.deltaY * 0.0014);
    const c = camRef.current;
    const [wx, wy] = toWorld(sx, sy, c, w, h);
    const scale = Math.max(0.02, Math.min(30, c.scale * factor));
    camRef.current = { x: wx - (sx - w / 2) / scale, y: wy + (sy - h / 2) / scale, scale };
    dirtyRef.current = true;
    updateScaleLabel();
  };

  const zoomCenter = (factor: number) => {
    const { w, h } = sizeRef.current;
    const c = camRef.current;
    const scale = Math.max(0.02, Math.min(30, c.scale * factor));
    camRef.current = { ...c, scale };
    dirtyRef.current = true;
    updateScaleLabel();
    void w; void h;
  };

  return (
    <div className="map-host" ref={hostRef} data-testid="cc-gis-host" data-map-key={gis?.map_key ?? ''}>
      <canvas className="map-base" ref={baseRef} aria-hidden="true" />
      <canvas
        className="map-dynamic"
        ref={dynRef}
        tabIndex={0}
        aria-label="Bản đồ GIS 2D tương tác Trung tâm điều hành"
        onPointerDown={handleDown}
        onPointerMove={handleMove}
        onPointerUp={handleUp}
        onPointerCancel={() => { dragRef.current = null; }}
        onWheel={handleWheel}
        onKeyDown={(e) => {
          const c = camRef.current;
          if (e.key === 'Home') { e.preventDefault(); fitMap(); }
          else if (e.key === '+' || e.key === '=') { e.preventDefault(); zoomCenter(1.3); }
          else if (e.key === '-') { e.preventDefault(); zoomCenter(0.76); }
          else if (e.key === 'ArrowLeft') { e.preventDefault(); c.x -= 60 / c.scale; dirtyRef.current = true; }
          else if (e.key === 'ArrowRight') { e.preventDefault(); c.x += 60 / c.scale; dirtyRef.current = true; }
          else if (e.key === 'ArrowUp') { e.preventDefault(); c.y += 60 / c.scale; dirtyRef.current = true; }
          else if (e.key === 'ArrowDown') { e.preventDefault(); c.y -= 60 / c.scale; dirtyRef.current = true; }
        }}
      />
      <div className="map-tools">
        <button type="button" onClick={fitMap} disabled={!gis} title="Vừa khung bản đồ">
          <Icon name="target" size={14} /> Tổng quan
        </button>
        <button type="button" onClick={() => zoomCenter(1.35)} disabled={!gis} aria-label="Phóng to" title="Phóng to">
          <Icon name="zoomIn" size={14} />
        </button>
        <button type="button" onClick={() => zoomCenter(0.74)} disabled={!gis} aria-label="Thu nhỏ" title="Thu nhỏ">
          <Icon name="zoomOut" size={14} />
        </button>
      </div>
      {(!gis || loading) && (
        <div className="map-empty">
          <strong>{loading ? 'Đang nạp bản đồ GIS…' : 'Chưa có dữ liệu bản đồ'}</strong>
          <span>{loading ? 'Đang tải hình học đường, nút giao và hạ tầng cấu hình.' : 'Chờ kết nối tới máy chủ mô phỏng ReFlux.'}</span>
        </div>
      )}
      <div className="map-legend">
        <span>Bắc hướng lên trên</span>
        <span>{scaleText}</span>
        <span>{gis ? `${gis.map_key.toUpperCase()} · ${gis.lines.length.toLocaleString('vi-VN')} đoạn đường · ${gis.devices.length.toLocaleString('vi-VN')} thiết bị` : 'Chờ dữ liệu'}</span>
      </div>
    </div>
  );
}
