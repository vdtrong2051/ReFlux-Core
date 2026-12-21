/**
 * OC-06F.2 — Shared Virtual Camera Engine (TypeScript production core).
 *
 * Matches `core/perception/virtual_camera.py` exactly:
 *   - Modes: FIXED_CCTV | UAV_FPV | UAV_NADIR
 *   - World transform: camera_world = parent_world * camera_local
 *   - Coordinate convention: local ENU (+X=East, +Y=North, +Z=Up),
 *     heading clockwise from North, pitch negative = downward (-89° = Nadir).
 *   - Bounded spatial query -> frustum classification -> Möller–Trumbore ray-triangle
 *     occlusion against compiled scene `buildings`/`structures` tiles -> projected
 *     8-corner vehicle bounding boxes tagged `SIMULATED_CAMERA_PROJECTION`.
 */

export type CameraMode = 'FIXED_CCTV' | 'UAV_FPV' | 'UAV_NADIR';
export type CameraAvailability = 'AVAILABLE' | 'OFFLINE' | 'STALE' | 'UNAVAILABLE' | 'NO_PARENT';
export type VisibilityClass =
  | 'VISIBLE'
  | 'OCCLUDED'
  | 'OUTSIDE_FRUSTUM'
  | 'BEHIND_CAMERA'
  | 'OUT_OF_RANGE'
  | 'UNKNOWN'
  | 'UNAVAILABLE';

export interface Vec3 {
  0: number;
  1: number;
  2: number;
}

export type Tuple3 = [number, number, number];

export interface LocalAttachment {
  offset_body_m: Tuple3; // (right, forward, up)
  pitch_deg: number;
  roll_deg: number;
  heading_offset_deg: number;
}

export type PoseSource = 'CONFIGURED' | 'RUNTIME_UAV' | 'ESTIMATED' | 'UNAVAILABLE';
export type ObservationStatus = 'AVAILABLE' | 'UNAVAILABLE' | 'UNKNOWN';

export interface SelectedObservationRecord {
  device_id: string;
  run_id: string | null;
  map_revision: string | null;
  kind: string | null;
  status: ObservationStatus;
  reason: string | null;
  sample_sim_ms: number | null;
  seq: number | null;
  received_at_ms: number;
  raw: Record<string, unknown>;
}

/** Compute exact signed observation age in seconds without clamping negative values. */
export function computeObservationFreshnessS(nowSimMs: number | null, sampleSimMs: number | null): number | null {
  if (typeof nowSimMs !== 'number' || !Number.isFinite(nowSimMs)) return null;
  if (typeof sampleSimMs !== 'number' || !Number.isFinite(sampleSimMs)) return null;
  return (nowSimMs - sampleSimMs) / 1000;
}

/**
 * Identity-validated, monotonic latest-valid observation selector (OC-06G.0-Fix01 B2).
 * - Rejects packets from a different run_id or missing device_id.
 * - Compares by (sample_sim_ms, seq) so older/out-of-order packets NEVER overwrite newer ones.
 * - A newer UNAVAILABLE packet DOES invalidate an older AVAILABLE packet.
 */
export function mergeObservationPacket(
  cache: Map<string, SelectedObservationRecord>,
  packet: Record<string, unknown>,
  activeRunId: string | null,
  activeMapRevision: string | null,
  receivedAtMs: number = Date.now(),
): { accepted: boolean; reason: string; record: SelectedObservationRecord | null } {
  const deviceId = String(packet.device_id ?? packet.sensor_id ?? '').trim();
  if (!deviceId) return { accepted: false, reason: 'MISSING_DEVICE_ID', record: null };

  const pktRunId = typeof packet.run_id === 'string' && packet.run_id.length > 0 ? packet.run_id : null;
  if (activeRunId && pktRunId && pktRunId !== activeRunId) {
    return { accepted: false, reason: 'RUN_ID_MISMATCH', record: null };
  }
  const pktMapRev = typeof packet.map_revision === 'string' && packet.map_revision.length > 0 ? packet.map_revision : null;
  if (activeMapRevision && pktMapRev && pktMapRev !== activeMapRevision) {
    return { accepted: false, reason: 'MAP_REVISION_MISMATCH', record: null };
  }

  const rawSample = packet.sample_sim_ms ?? packet.timestamp_sim_ms;
  const sampleSimMs = typeof rawSample === 'number' && Number.isFinite(rawSample) ? rawSample : null;
  if (sampleSimMs === null) {
    return { accepted: false, reason: 'MISSING_SAMPLE_TIMESTAMP', record: null };
  }
  const seq = typeof packet.seq === 'number' && Number.isFinite(packet.seq) ? packet.seq : null;
  const rawStatus = String(packet.status ?? 'UNKNOWN').toUpperCase();
  const status: ObservationStatus = rawStatus === 'AVAILABLE' ? 'AVAILABLE' : rawStatus === 'UNAVAILABLE' ? 'UNAVAILABLE' : 'UNKNOWN';
  const kind = typeof packet.device_kind === 'string' ? packet.device_kind : (typeof packet.kind === 'string' ? packet.kind : null);
  const reason = typeof packet.reason === 'string' ? packet.reason : null;

  const existing = cache.get(deviceId);
  if (existing && existing.sample_sim_ms !== null) {
    if (sampleSimMs < existing.sample_sim_ms) {
      return { accepted: false, reason: 'STALE_SAMPLE_SIM_MS', record: existing };
    }
    if (sampleSimMs === existing.sample_sim_ms) {
      if (seq !== null && existing.seq !== null && seq < existing.seq) {
        return { accepted: false, reason: 'STALE_SEQ', record: existing };
      }
      if (seq !== null && existing.seq !== null && seq === existing.seq) {
        // Prefer UNAVAILABLE on exact tie to fail closed; otherwise keep existing duplicate
        if (!(status === 'UNAVAILABLE' && existing.status === 'AVAILABLE')) {
          return { accepted: false, reason: 'DUPLICATE_SAMPLE', record: existing };
        }
      } else if (seq === null && existing.seq === null && !(status === 'UNAVAILABLE' && existing.status === 'AVAILABLE')) {
        return { accepted: false, reason: 'DUPLICATE_TIMESTAMP', record: existing };
      }
    }
  }

  const rec: SelectedObservationRecord = {
    device_id: deviceId,
    run_id: pktRunId ?? activeRunId,
    map_revision: pktMapRev ?? activeMapRevision,
    kind,
    status,
    reason,
    sample_sim_ms: sampleSimMs,
    seq,
    received_at_ms: receivedAtMs,
    raw: packet,
  };
  cache.set(deviceId, rec);
  return { accepted: true, reason: 'ACCEPTED', record: rec };
}

export interface VirtualCamSelectedDevice {
  device_id: string;
  device_type: 'FIXED_CAMERA' | 'UAV_CAMERA' | string;
  parent_station_id?: string | null;
  parent_device_id?: string | null;
  geo?: Tuple3 | null;
  orientation_deg?: Tuple3 | null;
  fov_h_deg?: number;
  range_m?: number;
  connectivity_state?: string;
  operational_state?: string;
  timestamp_sim_ms?: number | null;
  pose_source?: PoseSource;
}

export interface VirtualCameraSpecInput {
  camera_id: string;
  device_type: 'FIXED_CAMERA' | 'UAV_CAMERA' | string;
  mode: CameraMode;
  run_id: string | null;
  map_id: string | null;
  map_revision: string | null;
  parent_uav_id: string | null;
  configured_geo: Tuple3 | null; // [lon, lat, alt] or null when missing/invalid
  configured_orientation_deg: Tuple3 | null; // [heading, pitch, roll]
  fov_h_deg?: number;
  range_m?: number;
  near_m?: number;
  aspect?: number;
  connectivity_state?: string;
  now_sim_ms: number | null;
  sample_sim_ms: number | null;
  max_age_s?: number;
  parent_uav?: {
    uav_id: string;
    geo: Tuple3;
    heading_deg: number;
    state?: string;
    connectivity_state?: string;
    last_sim_ms?: number | null;
  } | null;
}

export interface VirtualCameraPose {
  camera_id: string;
  device_type: string;
  mode: CameraMode;
  run_id: string | null;
  map_id: string | null;
  map_revision: string | null;
  parent_uav_id: string | null;
  position_wgs84: Tuple3;
  orientation_deg: Tuple3; // [heading, pitch, roll]
  fov_h_deg: number;
  fov_v_deg: number;
  aspect: number;
  near_m: number;
  far_m: number;
  timestamp_sim_ms: number | null;
  freshness_s: number | null;
  availability: CameraAvailability;
  reason: string;
  local_transform: {
    offset_body_m: Tuple3;
    offset_enu_m: Tuple3;
    pitch_deg: number;
    roll_deg: number;
    heading_offset_deg: number;
  };
}

export interface SceneBlockerTile {
  path: string;
  layer: string;
  origin: Tuple3;
  radius: number;
  positions: Float32Array; // tile-local ECEF offsets (n * 3)
  indices: Uint32Array;    // triangle indices (idxCount)
  /** Pre-computed bounding box in tile-local ECEF for fast skip. */
  minX: number; minY: number; minZ: number;
  maxX: number; maxY: number; maxZ: number;
}

export interface CandidateVehicleInput {
  id: string;
  type_id: string;
  geo: Tuple3; // [lon, lat, alt]
  heading_deg: number;
  speed_mps?: number;
}

export interface TargetVisibilityResult {
  id: string;
  type_id: string;
  visibility: VisibilityClass;
  distance_m: number;
  depth_m?: number;
  blocker_distance_m?: number;
  blocker_id?: string;
  reason?: string;
  center_uv?: [number, number];
  bbox_uv?: [number, number, number, number];
  bbox_px?: [number, number, number, number];
  perception_source?: 'SIMULATED_CAMERA_PROJECTION';
}

export interface VirtualCameraEvaluation {
  camera_id: string;
  mode: CameraMode;
  availability: CameraAvailability;
  reason: string;
  observation_class: string;
  perception_source: 'SIMULATED_CAMERA_PROJECTION';
  timestamp_sim_ms: number | null;
  geometry_available: boolean;
  blocker_tiles_checked: number;
  detections: TargetVisibilityResult[];
  results: TargetVisibilityResult[];
  counts: {
    total: number;
    visible: number;
    occluded: number;
    outside_frustum: number;
    behind: number;
    out_of_range: number;
    unknown: number;
    unavailable: number;
  };
  coverage: {
    nominal_polygon_enu: Array<[number, number]>;
    visible_polygon_enu: Array<[number, number]>;
    nominal_area_m2: number;
    visible_area_m2: number;
    occluded_fraction: number | null;
  };
}

export const LOCAL_ATTACHMENTS: Record<CameraMode, LocalAttachment> = {
  FIXED_CCTV: { offset_body_m: [0, 0, 0], pitch_deg: -15, roll_deg: 0, heading_offset_deg: 0 },
  UAV_FPV: { offset_body_m: [0, 0.35, -0.35], pitch_deg: -12, roll_deg: 0, heading_offset_deg: 0 },
  UAV_NADIR: { offset_body_m: [0, 0, -0.9], pitch_deg: -89, roll_deg: 0, heading_offset_deg: 0 },
};

export const DEFAULT_PROFILES: Record<CameraMode, { fov_h_deg: number; near_m: number; far_m: number }> = {
  FIXED_CCTV: { fov_h_deg: 72, near_m: 0.5, far_m: 110 },
  UAV_FPV: { fov_h_deg: 84, near_m: 0.5, far_m: 180 },
  UAV_NADIR: { fov_h_deg: 78, near_m: 0.5, far_m: 180 },
};

export const VEHICLE_DIMS_M: Record<string, Tuple3> = {
  passenger: [4.5, 1.9, 1.5],
  car: [4.5, 1.9, 1.5],
  suv: [4.8, 2.0, 1.8],
  bus: [11.5, 2.5, 3.1],
  truck: [7.5, 2.4, 2.9],
  motorcycle: [2.0, 0.8, 1.3],
  ambulance: [5.4, 2.1, 2.4],
  police: [4.6, 1.9, 1.6],
};

const EPS = 1e-9;
const DEG2RAD = Math.PI / 180;
const RAD2DEG = 180 / Math.PI;
const EARTH_R = 6378137.0;

export function computeFovVDeg(fovHDeg: number, aspect: number): number {
  const halfH = (fovHDeg * DEG2RAD) / 2;
  return 2 * Math.atan(Math.tan(halfH) / Math.max(0.1, aspect)) * RAD2DEG;
}

export function bodyOffsetToEnu(offset: Tuple3, headingDeg: number): Tuple3 {
  const hr = headingDeg * DEG2RAD;
  const s = Math.sin(hr);
  const c = Math.cos(hr);
  const [rx, fy, uz] = offset;
  return [rx * c + fy * s, -rx * s + fy * c, uz];
}

export function offsetGeoByEnu(geo: Tuple3, enu: Tuple3): Tuple3 {
  const latRad = geo[1] * DEG2RAD;
  const mPerDegLat = 111132.92;
  const mPerDegLon = Math.max(1.0, (Math.PI / 180) * EARTH_R * Math.cos(latRad));
  return [
    geo[0] + enu[0] / mPerDegLon,
    geo[1] + enu[1] / mPerDegLat,
    Math.max(0.2, geo[2] + enu[2]),
  ];
}

export function geoDeltaToEnu(origin: Tuple3, target: Tuple3): Tuple3 {
  const latRad = origin[1] * DEG2RAD;
  const mPerDegLat = 111132.92;
  const mPerDegLon = Math.max(1.0, (Math.PI / 180) * EARTH_R * Math.cos(latRad));
  return [
    (target[0] - origin[0]) * mPerDegLon,
    (target[1] - origin[1]) * mPerDegLat,
    target[2] - origin[2],
  ];
}

/** WGS84 [lon, lat, alt] -> ECEF [x, y, z] matching Cesium.Cartesian3.fromDegrees. */
export function wgs84ToEcef(geo: Tuple3): Tuple3 {
  const a = 6378137.0;
  const e2 = 6.6943799901413165e-3;
  const lon = geo[0] * DEG2RAD;
  const lat = geo[1] * DEG2RAD;
  const h = geo[2] || 0;
  const sinLat = Math.sin(lat);
  const cosLat = Math.cos(lat);
  const N = a / Math.sqrt(1 - e2 * sinLat * sinLat);
  return [
    (N + h) * cosLat * Math.cos(lon),
    (N + h) * cosLat * Math.sin(lon),
    (N * (1 - e2) + h) * sinLat,
  ];
}

export function enuAxesAtWgs84(geo: Tuple3): { east: Tuple3; north: Tuple3; up: Tuple3 } {
  const lon = geo[0] * DEG2RAD;
  const lat = geo[1] * DEG2RAD;
  const sl = Math.sin(lon), cl = Math.cos(lon);
  const sp = Math.sin(lat), cp = Math.cos(lat);
  return {
    east: [-sl, cl, 0],
    north: [-sp * cl, -sp * sl, cp],
    up: [cp * cl, cp * sl, sp],
  };
}

export function enuVecToEcef(geo: Tuple3, enu: Tuple3): Tuple3 {
  const { east, north, up } = enuAxesAtWgs84(geo);
  return [
    enu[0] * east[0] + enu[1] * north[0] + enu[2] * up[0],
    enu[0] * east[1] + enu[1] * north[1] + enu[2] * up[1],
    enu[0] * east[2] + enu[1] * north[2] + enu[2] * up[2],
  ];
}

export function cameraBasisEnu(headingDeg: number, pitchDeg: number, rollDeg = 0): {
  right: Tuple3;
  up: Tuple3;
  fwd: Tuple3;
} {
  const hr = headingDeg * DEG2RAD;
  const pr = pitchDeg * DEG2RAD;
  const rr = rollDeg * DEG2RAD;
  const cp = Math.cos(pr);
  const fwd: Tuple3 = [Math.sin(hr) * cp, Math.cos(hr) * cp, Math.sin(pr)];
  const right0: Tuple3 = [Math.cos(hr), -Math.sin(hr), 0];
  const up0: Tuple3 = [
    right0[1] * fwd[2] - right0[2] * fwd[1],
    right0[2] * fwd[0] - right0[0] * fwd[2],
    right0[0] * fwd[1] - right0[1] * fwd[0],
  ];
  if (Math.abs(rr) > EPS) {
    const cr = Math.cos(rr);
    const sr = Math.sin(rr);
    return {
      right: [right0[0] * cr + up0[0] * sr, right0[1] * cr + up0[1] * sr, right0[2] * cr + up0[2] * sr],
      up: [-right0[0] * sr + up0[0] * cr, -right0[1] * sr + up0[1] * cr, -right0[2] * sr + up0[2] * cr],
      fwd,
    };
  }
  return { right: right0, up: up0, fwd };
}

function isValidGeo(geo: Tuple3 | null | undefined): geo is Tuple3 {
  if (!geo || geo.length < 2) return false;
  const [lon, lat, alt] = geo;
  return (
    Number.isFinite(lon) &&
    Number.isFinite(lat) &&
    Math.abs(lon) <= 180 &&
    Math.abs(lat) <= 90 &&
    (alt === undefined || Number.isFinite(alt))
  );
}

const BOX_EDGES: ReadonlyArray<[number, number]> = [
  [0, 1], [2, 3], [4, 5], [6, 7],
  [0, 2], [1, 3], [4, 6], [5, 7],
  [0, 4], [1, 5], [2, 6], [3, 7],
];

function liangBarskyClip01(u0: number, v0: number, u1: number, v1: number): [number, number, number, number] | null {
  const du = u1 - u0;
  const dv = v1 - v0;
  let t0 = 0;
  let t1 = 1;
  const edges: Array<[number, number]> = [[-du, u0], [du, 1 - u0], [-dv, v0], [dv, 1 - v0]];
  for (const [p, q] of edges) {
    if (Math.abs(p) < EPS) {
      if (q < 0) return null;
    } else {
      const r = q / p;
      if (p < 0) {
        if (r > t1) return null;
        if (r > t0) t0 = r;
      } else {
        if (r < t0) return null;
        if (r < t1) t1 = r;
      }
    }
  }
  return [u0 + t0 * du, v0 + t0 * dv, u0 + t1 * du, v0 + t1 * dv];
}

export interface ClippedBboxResult {
  bbox_uv: [number, number, number, number];
  bbox_px: [number, number, number, number];
  near_clipped: boolean;
  viewport_clipped: boolean;
  clipped_vertices: number;
}

function cross2(o: [number, number], a: [number, number], b: [number, number]): number {
  return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
}

function convexHull2d(pts: Array<[number, number]>): Array<[number, number]> {
  const seen = new Set<string>();
  const uniq: Array<[number, number]> = [];
  for (const [x, y] of pts) {
    const k = `${x.toFixed(10)},${y.toFixed(10)}`;
    if (!seen.has(k)) { seen.add(k); uniq.push([x, y]); }
  }
  uniq.sort((a, b) => (a[0] !== b[0] ? a[0] - b[0] : a[1] - b[1]));
  if (uniq.length <= 2) return uniq;
  const lower: Array<[number, number]> = [];
  for (const p of uniq) {
    while (lower.length >= 2 && cross2(lower[lower.length - 2], lower[lower.length - 1], p) <= 1e-12) lower.pop();
    lower.push(p);
  }
  const upper: Array<[number, number]> = [];
  for (let i = uniq.length - 1; i >= 0; i--) {
    const p = uniq[i];
    while (upper.length >= 2 && cross2(upper[upper.length - 2], upper[upper.length - 1], p) <= 1e-12) upper.pop();
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  const hull = lower.concat(upper);
  return hull.length ? hull : uniq;
}

function sutherlandHodgmanClip01(poly: Array<[number, number]>): Array<[number, number]> {
  if (!poly.length) return [];
  const clipEdge = (
    pts: Array<[number, number]>,
    inside: (p: [number, number]) => boolean,
    intersect: (a: [number, number], b: [number, number]) => [number, number],
  ): Array<[number, number]> => {
    if (!pts.length) return [];
    const out: Array<[number, number]> = [];
    let prev = pts[pts.length - 1];
    let prevIn = inside(prev);
    for (const cur of pts) {
      const curIn = inside(cur);
      if (curIn) {
        if (!prevIn) out.push(intersect(prev, cur));
        out.push(cur);
      } else if (prevIn) {
        out.push(intersect(prev, cur));
      }
      prev = cur;
      prevIn = curIn;
    }
    return out;
  };
  const ixU = (a: [number, number], b: [number, number], u: number): [number, number] => {
    const du = b[0] - a[0];
    const t = Math.abs(du) < EPS ? 0 : (u - a[0]) / du;
    return [u, a[1] + t * (b[1] - a[1])];
  };
  const ixV = (a: [number, number], b: [number, number], v: number): [number, number] => {
    const dv = b[1] - a[1];
    const t = Math.abs(dv) < EPS ? 0 : (v - a[1]) / dv;
    return [a[0] + t * (b[0] - a[0]), v];
  };
  let pts = poly;
  pts = clipEdge(pts, (p) => p[0] >= -EPS, (a, b) => ixU(a, b, 0));
  pts = clipEdge(pts, (p) => p[0] <= 1 + EPS, (a, b) => ixU(a, b, 1));
  pts = clipEdge(pts, (p) => p[1] >= -EPS, (a, b) => ixV(a, b, 0));
  pts = clipEdge(pts, (p) => p[1] <= 1 + EPS, (a, b) => ixV(a, b, 1));
  return pts;
}

function boxCornersEnuAndCam(
  cam: VirtualCameraPose,
  baseEnu: Tuple3,
  headingDeg: number,
  dimsLwh: Tuple3,
): { enuPts: Tuple3[]; camPts: Tuple3[] } {
  const [lenM, widM, hgtM] = dimsLwh;
  const { right, up, fwd } = cameraBasisEnu(cam.orientation_deg[0], cam.orientation_deg[1], cam.orientation_deg[2]);
  const hr = headingDeg * DEG2RAD;
  const fx = Math.sin(hr), fy = Math.cos(hr);
  const sideX = Math.cos(hr), sideY = -Math.sin(hr);
  const enuPts: Tuple3[] = [];
  const camPts: Tuple3[] = [];
  for (const sl of [-0.5, 0.5]) {
    for (const sw of [-0.5, 0.5]) {
      for (const sz of [0, 1]) {
        const rx = baseEnu[0] + fx * sl * lenM + sideX * sw * widM;
        const ry = baseEnu[1] + fy * sl * lenM + sideY * sw * widM;
        const rz = baseEnu[2] + sz * hgtM;
        enuPts.push([rx, ry, rz]);
        camPts.push([
          rx * right[0] + ry * right[1] + rz * right[2],
          rx * up[0] + ry * up[1] + rz * up[2],
          rx * fwd[0] + ry * fwd[1] + rz * fwd[2],
        ]);
      }
    }
  }
  return { enuPts, camPts };
}

/**
 * Project an oriented 3D bounding box (in camera-relative ENU coordinates) via
 * convex 3D near-plane clipping (zc = cam.near_m) -> 2D monotonic-chain convex hull
 * -> Sutherland-Hodgman clip against [0,1]x[0,1]. Matches
 * `core/perception/virtual_camera.py:project_clipped_bbox_enu`.
 */
export function projectClippedBboxEnu(
  cam: VirtualCameraPose,
  baseEnu: Tuple3,
  headingDeg: number,
  dimsLwh: Tuple3,
  width = 1280,
  height = 720,
): ClippedBboxResult | null {
  const [lenM, widM, hgtM] = dimsLwh;
  if (lenM < 0 || widM < 0 || hgtM < 0 || width <= 0 || height <= 0) return null;
  if (![...baseEnu, headingDeg, lenM, widM, hgtM].every(Number.isFinite)) return null;
  const { camPts: cornersCam } = boxCornersEnuAndCam(cam, baseEnu, headingDeg, dimsLwh);
  const tanH = Math.tan((cam.fov_h_deg * DEG2RAD) / 2);
  const tanV = Math.tan((cam.fov_v_deg * DEG2RAD) / 2);
  const nearZ = cam.near_m;

  const valid3d: Tuple3[] = [];
  let nearClipped = false;
  for (const pt of cornersCam) {
    if (pt[2] >= nearZ - EPS) {
      valid3d.push([pt[0], pt[1], Math.max(nearZ, pt[2])]);
    } else {
      nearClipped = true;
    }
  }
  if (!valid3d.length) return null;

  for (const [i0, i1] of BOX_EDGES) {
    const p0 = cornersCam[i0];
    const p1 = cornersCam[i1];
    const in0 = p0[2] >= nearZ - EPS;
    const in1 = p1[2] >= nearZ - EPS;
    if (in0 !== in1) {
      const dz = p1[2] - p0[2];
      if (Math.abs(dz) > EPS) {
        const t = Math.max(0, Math.min(1, (nearZ - p0[2]) / dz));
        valid3d.push([
          p0[0] + t * (p1[0] - p0[0]),
          p0[1] + t * (p1[1] - p0[1]),
          nearZ,
        ]);
      }
    }
  }

  const projUv: Array<[number, number]> = [];
  let viewportClipped = false;
  for (const pt of valid3d) {
    const u = 0.5 * (pt[0] / pt[2] / tanH + 1);
    const v = 0.5 * (1 - pt[1] / pt[2] / tanV);
    if (!Number.isFinite(u) || !Number.isFinite(v)) continue;
    if (u < -EPS || u > 1 + EPS || v < -EPS || v > 1 + EPS) viewportClipped = true;
    projUv.push([u, v]);
  }
  if (!projUv.length) return null;

  const hull = convexHull2d(projUv);
  let clippedPoly: Array<[number, number]>;
  if (hull.length === 1) {
    const [u, v] = hull[0];
    if (u < -EPS || u > 1 + EPS || v < -EPS || v > 1 + EPS) return null;
    clippedPoly = [[Math.max(0, Math.min(1, u)), Math.max(0, Math.min(1, v))]];
  } else if (hull.length === 2) {
    const seg = liangBarskyClip01(hull[0][0], hull[0][1], hull[1][0], hull[1][1]);
    if (!seg) return null;
    clippedPoly = [[seg[0], seg[1]], [seg[2], seg[3]]];
  } else {
    clippedPoly = sutherlandHodgmanClip01(hull);
  }
  if (!clippedPoly.length) return null;

  const us = clippedPoly.map((p) => Math.max(0, Math.min(1, p[0]))).filter(Number.isFinite);
  const vs = clippedPoly.map((p) => Math.max(0, Math.min(1, p[1]))).filter(Number.isFinite);
  if (!us.length || !vs.length) return null;

  const u0 = Math.min(...us), u1 = Math.max(...us);
  const v0 = Math.min(...vs), v1 = Math.max(...vs);
  return {
    bbox_uv: [Number(u0.toFixed(4)), Number(v0.toFixed(4)), Number(u1.toFixed(4)), Number(v1.toFixed(4))],
    bbox_px: [Number((u0 * width).toFixed(2)), Number((v0 * height).toFixed(2)), Number((u1 * width).toFixed(2)), Number((v1 * height).toFixed(2))],
    near_clipped: nearClipped,
    viewport_clipped: viewportClipped,
    clipped_vertices: clippedPoly.length,
  };
}

export function resolveVirtualCameraPose(input: VirtualCameraSpecInput): VirtualCameraPose {
  const prof = DEFAULT_PROFILES[input.mode];
  const fovH = input.fov_h_deg && input.fov_h_deg > 0 ? input.fov_h_deg : prof.fov_h_deg;
  const farM = input.range_m && input.range_m > 0 ? input.range_m : prof.far_m;
  const nearM = input.near_m && input.near_m > 0 ? input.near_m : prof.near_m;
  const aspect = input.aspect && input.aspect > 0 ? input.aspect : 16 / 9;
  const fovV = computeFovVDeg(fovH, aspect);
  const lt = LOCAL_ATTACHMENTS[input.mode];
  const maxAgeS = input.max_age_s ?? 5.0;
  const conn = (input.connectivity_state || 'UNKNOWN').toUpperCase();
  const safeGeo: Tuple3 = isValidGeo(input.configured_geo) ? input.configured_geo : [0, 0, 0];
  const safeOri: Tuple3 = input.configured_orientation_deg ?? [0, lt.pitch_deg, lt.roll_deg];

  const makeUnavailable = (availability: CameraAvailability, reason: string, geo: Tuple3, ori: Tuple3, ts: number | null, fresh: number | null): VirtualCameraPose => ({
    camera_id: input.camera_id,
    device_type: input.device_type,
    mode: input.mode,
    run_id: input.run_id,
    map_id: input.map_id,
    map_revision: input.map_revision,
    parent_uav_id: input.parent_uav?.uav_id ?? input.parent_uav_id,
    position_wgs84: geo,
    orientation_deg: ori,
    fov_h_deg: fovH,
    fov_v_deg: fovV,
    aspect,
    near_m: nearM,
    far_m: farM,
    timestamp_sim_ms: ts,
    freshness_s: fresh,
    availability,
    reason,
    local_transform: {
      offset_body_m: lt.offset_body_m,
      offset_enu_m: [0, 0, 0],
      pitch_deg: lt.pitch_deg,
      roll_deg: lt.roll_deg,
      heading_offset_deg: lt.heading_offset_deg,
    },
  });

  if (conn === 'OFFLINE' || conn === 'UNKNOWN') {
    return makeUnavailable(conn === 'OFFLINE' ? 'OFFLINE' : 'UNAVAILABLE', `CONNECTIVITY_${conn}`, safeGeo, safeOri, input.sample_sim_ms, null);
  }

  const isUavMode = input.device_type === 'UAV_CAMERA' || input.mode === 'UAV_FPV' || input.mode === 'UAV_NADIR';
  if (isUavMode) {
    const uav = input.parent_uav;
    if (!uav || !isValidGeo(uav.geo)) {
      return makeUnavailable('NO_PARENT', 'PARENT_UAV_MISSING', safeGeo, safeOri, null, null);
    }
    const uavConn = (uav.connectivity_state || 'UNKNOWN').toUpperCase();
    if (uavConn === 'OFFLINE' || uavConn === 'UNKNOWN') {
      return makeUnavailable(uavConn === 'OFFLINE' ? 'OFFLINE' : 'UNAVAILABLE', `PARENT_UAV_${uavConn}`, uav.geo, [uav.heading_deg, lt.pitch_deg, lt.roll_deg], uav.last_sim_ms ?? input.sample_sim_ms, null);
    }
    const ts = uav.last_sim_ms ?? input.sample_sim_ms ?? null;
    const fresh = input.now_sim_ms != null && ts != null ? (input.now_sim_ms - ts) / 1000 : null;
    if (fresh != null && fresh > maxAgeS) {
      return makeUnavailable('STALE', 'TELEMETRY_STALE', uav.geo, [uav.heading_deg, lt.pitch_deg, lt.roll_deg], ts, fresh);
    }
    const offEnu = bodyOffsetToEnu(lt.offset_body_m, uav.heading_deg);
    const camGeo = offsetGeoByEnu(uav.geo, offEnu);
    const camHeading = ((uav.heading_deg + lt.heading_offset_deg) % 360 + 360) % 360;
    return {
      camera_id: input.camera_id,
      device_type: input.device_type,
      mode: input.mode,
      run_id: input.run_id,
      map_id: input.map_id,
      map_revision: input.map_revision,
      parent_uav_id: uav.uav_id,
      position_wgs84: camGeo,
      orientation_deg: [camHeading, Math.max(-89.9, Math.min(89.9, lt.pitch_deg)), lt.roll_deg],
      fov_h_deg: fovH,
      fov_v_deg: fovV,
      aspect,
      near_m: nearM,
      far_m: farM,
      timestamp_sim_ms: ts,
      freshness_s: fresh,
      availability: 'AVAILABLE',
      reason: 'OK',
      local_transform: {
        offset_body_m: lt.offset_body_m,
        offset_enu_m: offEnu,
        pitch_deg: lt.pitch_deg,
        roll_deg: lt.roll_deg,
        heading_offset_deg: lt.heading_offset_deg,
      },
    };
  }

  // FIXED_CCTV — never fabricate coordinates or orientation if missing/invalid
  if (!isValidGeo(input.configured_geo) || input.configured_geo.length < 3 || !Number.isFinite(input.configured_geo[2])) {
    return makeUnavailable('UNAVAILABLE', 'INVALID_OR_MISSING_POSE', [0, 0, 0], safeOri, input.sample_sim_ms, null);
  }
  if (!input.configured_orientation_deg || input.configured_orientation_deg.length < 2 || !Number.isFinite(input.configured_orientation_deg[0]) || !Number.isFinite(input.configured_orientation_deg[1])) {
    return makeUnavailable('UNAVAILABLE', 'INVALID_OR_MISSING_ORIENTATION', input.configured_geo, [0, 0, 0], input.sample_sim_ms, null);
  }
  const ts = input.sample_sim_ms ?? null;
  const fresh = computeObservationFreshnessS(input.now_sim_ms, ts);
  if (fresh != null && fresh > maxAgeS) {
    return makeUnavailable('STALE', 'TELEMETRY_STALE', input.configured_geo, safeOri, ts, fresh);
  }
  // FIXED_CCTV — ReFlux GD2 configs store positive downward tilt (e.g. +25° = look 25° down).
  const rawPitch = input.configured_orientation_deg[1];
  const signedPitch = rawPitch > 0 ? -rawPitch : rawPitch;
  const h = ((input.configured_orientation_deg[0] % 360) + 360) % 360;
  const p = Math.max(-89.9, Math.min(89.9, signedPitch));
  const r = Number.isFinite(input.configured_orientation_deg[2]) ? input.configured_orientation_deg[2] : 0;
  return {
    camera_id: input.camera_id,
    device_type: input.device_type,
    mode: 'FIXED_CCTV',
    run_id: input.run_id,
    map_id: input.map_id,
    map_revision: input.map_revision,
    parent_uav_id: null,
    position_wgs84: [input.configured_geo[0], input.configured_geo[1], input.configured_geo[2]],
    orientation_deg: [h, p, r],
    fov_h_deg: fovH,
    fov_v_deg: fovV,
    aspect,
    near_m: nearM,
    far_m: farM,
    timestamp_sim_ms: ts,
    freshness_s: fresh,
    availability: 'AVAILABLE',
    reason: 'OK',
    local_transform: {
      offset_body_m: [0, 0, 0],
      offset_enu_m: [0, 0, 0],
      pitch_deg: p,
      roll_deg: r,
      heading_offset_deg: 0,
    },
  };
}

/** Decode ReFlux compiled binary scene tile (uint32 n, uint32 idxCount, Float32 positions, Uint32 indices). */
export function decodeBlockerTile(
  meta: { path: string; layer: string; origin: Tuple3; radius: number },
  buf: ArrayBuffer,
): SceneBlockerTile | null {
  if (buf.byteLength < 8) return null;
  const dv = new DataView(buf);
  const n = dv.getUint32(0, true);
  const idxCount = dv.getUint32(4, true);
  if (!n || idxCount % 3 || buf.byteLength !== 8 + n * 12 + idxCount * 4) return null;
  const positions = new Float32Array(buf, 8, n * 3);
  const indices = new Uint32Array(buf, 8 + n * 12, idxCount);
  let minX = Infinity, minY = Infinity, minZ = Infinity;
  let maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
  for (let i = 0; i < n; i++) {
    const x = positions[i * 3];
    const y = positions[i * 3 + 1];
    const z = positions[i * 3 + 2];
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (z < minZ) minZ = z;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
    if (z > maxZ) maxZ = z;
  }
  return { path: meta.path, layer: meta.layer, origin: meta.origin, radius: meta.radius, positions, indices, minX, minY, minZ, maxX, maxY, maxZ };
}

function rayAabbHit(
  ox: number, oy: number, oz: number,
  dx: number, dy: number, dz: number,
  minX: number, minY: number, minZ: number,
  maxX: number, maxY: number, maxZ: number,
  maxT: number,
): boolean {
  let tmin = 0;
  let tmax = maxT;
  const axes: Array<[number, number, number, number]> = [
    [ox, dx, minX, maxX],
    [oy, dy, minY, maxY],
    [oz, dz, minZ, maxZ],
  ];
  for (const [o, d, lo, hi] of axes) {
    if (Math.abs(d) < EPS) {
      if (o < lo || o > hi) return false;
    } else {
      const inv = 1 / d;
      let t1 = (lo - o) * inv;
      let t2 = (hi - o) * inv;
      if (t1 > t2) { const tmp = t1; t1 = t2; t2 = tmp; }
      if (t1 > tmin) tmin = t1;
      if (t2 < tmax) tmax = t2;
      if (tmin > tmax) return false;
    }
  }
  return true;
}

/** Cast ECEF ray against all relevant building/structure tiles; returns nearest hit distance or null. */
export function raycastBlockerTiles(
  originEcef: Tuple3,
  dirEcef: Tuple3,
  minT: number,
  maxT: number,
  tiles: SceneBlockerTile[],
): { t: number; tilePath: string } | null {
  let bestT = maxT;
  let bestPath: string | null = null;
  const [dx, dy, dz] = dirEcef;

  for (const tile of tiles) {
    const ox = originEcef[0] - tile.origin[0];
    const oy = originEcef[1] - tile.origin[1];
    const oz = originEcef[2] - tile.origin[2];
    if (!rayAabbHit(ox, oy, oz, dx, dy, dz, tile.minX, tile.minY, tile.minZ, tile.maxX, tile.maxY, tile.maxZ, bestT)) {
      continue;
    }
    const pos = tile.positions;
    const idx = tile.indices;
    for (let i = 0; i < idx.length; i += 3) {
      const i0 = idx[i] * 3;
      const i1 = idx[i + 1] * 3;
      const i2 = idx[i + 2] * 3;
      const ax = pos[i0], ay = pos[i0 + 1], az = pos[i0 + 2];
      const e1x = pos[i1] - ax, e1y = pos[i1 + 1] - ay, e1z = pos[i1 + 2] - az;
      const e2x = pos[i2] - ax, e2y = pos[i2 + 1] - ay, e2z = pos[i2 + 2] - az;
      const hx = dy * e2z - dz * e2y;
      const hy = dz * e2x - dx * e2z;
      const hz = dx * e2y - dy * e2x;
      const det = e1x * hx + e1y * hy + e1z * hz;
      if (det > -EPS && det < EPS) continue;
      const invDet = 1 / det;
      const sx = ox - ax, sy = oy - ay, sz = oz - az;
      const u = invDet * (sx * hx + sy * hy + sz * hz);
      if (u < -EPS || u > 1 + EPS) continue;
      const qx = sy * e1z - sz * e1y;
      const qy = sz * e1x - sx * e1z;
      const qz = sx * e1y - sy * e1x;
      const v = invDet * (dx * qx + dy * qy + dz * qz);
      if (v < -EPS || u + v > 1 + EPS) continue;
      const t = invDet * (e2x * qx + e2y * qy + e2z * qz);
      if (t >= minT && t < bestT) {
        bestT = t;
        bestPath = tile.path;
      }
    }
  }
  return bestPath ? { t: bestT, tilePath: bestPath } : null;
}

export function projectEnuPoint(
  cam: VirtualCameraPose,
  relEnu: Tuple3,
  width = 1280,
  height = 720,
): { classification: VisibilityClass; distance_m: number; depth_m: number; uv?: [number, number]; px?: [number, number] } {
  const { right, up, fwd } = cameraBasisEnu(cam.orientation_deg[0], cam.orientation_deg[1], cam.orientation_deg[2]);
  const dist = Math.hypot(relEnu[0], relEnu[1], relEnu[2]);
  const xc = relEnu[0] * right[0] + relEnu[1] * right[1] + relEnu[2] * right[2];
  const yc = relEnu[0] * up[0] + relEnu[1] * up[1] + relEnu[2] * up[2];
  const zc = relEnu[0] * fwd[0] + relEnu[1] * fwd[1] + relEnu[2] * fwd[2];
  if (dist > cam.far_m) return { classification: 'OUT_OF_RANGE', distance_m: dist, depth_m: zc };
  if (zc <= cam.near_m) return { classification: 'BEHIND_CAMERA', distance_m: dist, depth_m: zc };
  const tanH = Math.tan((cam.fov_h_deg * DEG2RAD) / 2);
  const tanV = Math.tan((cam.fov_v_deg * DEG2RAD) / 2);
  const ndcX = xc / zc / tanH;
  const ndcY = yc / zc / tanV;
  if (Math.abs(ndcX) > 1 || Math.abs(ndcY) > 1) return { classification: 'OUTSIDE_FRUSTUM', distance_m: dist, depth_m: zc };
  const u = 0.5 * (ndcX + 1);
  const v = 0.5 * (1 - ndcY);
  return { classification: 'VISIBLE', distance_m: dist, depth_m: zc, uv: [u, v], px: [u * width, v * height] };
}

function polygonArea(pts: Array<[number, number]>): number {
  let a = 0;
  for (let i = 0; i < pts.length; i++) {
    const j = (i + 1) % pts.length;
    a += pts[i][0] * pts[j][1] - pts[j][0] * pts[i][1];
  }
  return Math.abs(a) * 0.5;
}

export function evaluateVirtualCamera(
  cam: VirtualCameraPose,
  vehicles: CandidateVehicleInput[],
  blockerTiles: SceneBlockerTile[] | null,
  options?: { geometryAvailable?: boolean; width?: number; height?: number; coverageRays?: number },
): VirtualCameraEvaluation {
  const width = options?.width ?? 1280;
  const height = options?.height ?? 720;
  const geometryAvailable = options?.geometryAvailable ?? blockerTiles !== null;
  const counts = { total: vehicles.length, visible: 0, occluded: 0, outside_frustum: 0, behind: 0, out_of_range: 0, unknown: 0, unavailable: 0 };

  if (cam.availability !== 'AVAILABLE') {
    counts.unavailable = vehicles.length;
    return {
      camera_id: cam.camera_id,
      mode: cam.mode,
      availability: cam.availability,
      reason: cam.reason,
      observation_class: 'UNAVAILABLE_OBSERVATION',
      perception_source: 'SIMULATED_CAMERA_PROJECTION',
      timestamp_sim_ms: cam.timestamp_sim_ms,
      geometry_available: false,
      blocker_tiles_checked: 0,
      detections: [],
      results: [],
      counts,
      coverage: { nominal_polygon_enu: [], visible_polygon_enu: [], nominal_area_m2: 0, visible_area_m2: 0, occluded_fraction: null },
    };
  }

  const camEcef = wgs84ToEcef(cam.position_wgs84);
  const relevantTiles = (blockerTiles ?? []).filter((t) => {
    const dx = t.origin[0] - camEcef[0];
    const dy = t.origin[1] - camEcef[1];
    const dz = t.origin[2] - camEcef[2];
    return Math.hypot(dx, dy, dz) - t.radius <= cam.far_m;
  });

  // Coverage footprint (nominal wedge vs occluded-aware visible sector sampled across horizontal FOV)
  const rays = options?.coverageRays ?? 25;
  const halfFov = cam.fov_h_deg * 0.5;
  const nominalPoly: Array<[number, number]> = [[0, 0]];
  const visiblePoly: Array<[number, number]> = [[0, 0]];
  const nadirMode = cam.mode === 'UAV_NADIR' || cam.orientation_deg[1] <= -80;

  if (nadirMode) {
    // Ground footprint circle/rect approximated from altitude and FOV
    const alt = Math.max(2, cam.position_wgs84[2]);
    const halfW = Math.min(cam.far_m, alt * Math.tan((cam.fov_h_deg * DEG2RAD) / 2));
    const halfH = Math.min(cam.far_m, alt * Math.tan((cam.fov_v_deg * DEG2RAD) / 2));
    const hr = cam.orientation_deg[0] * DEG2RAD;
    const fx = Math.sin(hr), fy = Math.cos(hr);
    const rx = Math.cos(hr), ry = -Math.sin(hr);
    const corners: Array<[number, number]> = [[-halfW, -halfH], [halfW, -halfH], [halfW, halfH], [-halfW, halfH]];
    nominalPoly.length = 0;
    visiblePoly.length = 0;
    for (const [cx, cy] of corners) {
      const e = rx * cx + fx * cy;
      const n = ry * cx + fy * cy;
      nominalPoly.push([Number(e.toFixed(2)), Number(n.toFixed(2))]);
      if (geometryAvailable) {
        const endEnu: Tuple3 = [e, n, -alt + 1.5];
        const dEnu = Math.hypot(endEnu[0], endEnu[1], endEnu[2]);
        const dirEcef = enuVecToEcef(cam.position_wgs84, [endEnu[0] / dEnu, endEnu[1] / dEnu, endEnu[2] / dEnu]);
        const hit = raycastBlockerTiles(camEcef, dirEcef, cam.near_m, dEnu, relevantTiles);
        const frac = hit ? Math.max(0.05, hit.t / dEnu) : 1;
        visiblePoly.push([Number((e * frac).toFixed(2)), Number((n * frac).toFixed(2))]);
      } else {
        visiblePoly.push([Number(e.toFixed(2)), Number(n.toFixed(2))]);
      }
    }
  } else {
    for (let i = 0; i < rays; i++) {
      const ang = cam.orientation_deg[0] - halfFov + (cam.fov_h_deg * i) / Math.max(1, rays - 1);
      const ar = ang * DEG2RAD;
      const e = Math.sin(ar) * cam.far_m;
      const n = Math.cos(ar) * cam.far_m;
      nominalPoly.push([Number(e.toFixed(2)), Number(n.toFixed(2))]);
      if (geometryAvailable) {
        const dVec = [Math.sin(ar), Math.cos(ar), Math.max(-0.35, Math.sin(cam.orientation_deg[1] * DEG2RAD))] as Tuple3;
        const dn = Math.hypot(dVec[0], dVec[1], dVec[2]);
        const dirEcef = enuVecToEcef(cam.position_wgs84, [dVec[0] / dn, dVec[1] / dn, dVec[2] / dn]);
        const hit = raycastBlockerTiles(camEcef, dirEcef, cam.near_m, cam.far_m, relevantTiles);
        const rVis = hit ? Math.max(cam.near_m, hit.t) : cam.far_m;
        visiblePoly.push([Number((Math.sin(ar) * rVis).toFixed(2)), Number((Math.cos(ar) * rVis).toFixed(2))]);
      } else {
        visiblePoly.push([Number(e.toFixed(2)), Number(n.toFixed(2))]);
      }
    }
  }

  const nomArea = polygonArea(nominalPoly);
  const visArea = geometryAvailable ? polygonArea(visiblePoly) : 0;
  const occFrac = geometryAvailable && nomArea > 1 ? Math.max(0, Math.min(1, 1 - visArea / nomArea)) : null;

  // Bounded spatial query + frustum + occlusion + 8-corner bbox projection
  const results: TargetVisibilityResult[] = [];
  const detections: TargetVisibilityResult[] = [];

  for (const v of vehicles) {
    const dims = VEHICLE_DIMS_M[v.type_id] ?? VEHICLE_DIMS_M.passenger;
    const [lenM, widM, hgtM] = dims;
    const centerGeo: Tuple3 = [v.geo[0], v.geo[1], (v.geo[2] || 0) + Math.min(1.2, hgtM * 0.6)];
    const relEnu = geoDeltaToEnu(cam.position_wgs84, centerGeo);
    const dist = Math.hypot(relEnu[0], relEnu[1], relEnu[2]);
    const boundingRadius = 0.5 * Math.hypot(lenM, widM, hgtM);

    // Conservative bounding-sphere broad-phase range check (never center-only rejection!)
    if (dist - boundingRadius > cam.far_m) {
      counts.out_of_range += 1;
      results.push({ id: v.id, type_id: v.type_id, visibility: 'OUT_OF_RANGE', distance_m: Number(dist.toFixed(2)) });
      continue;
    }

    const proj = projectEnuPoint(cam, relEnu, width, height);
    const baseEnu = geoDeltaToEnu(cam.position_wgs84, [v.geo[0], v.geo[1], v.geo[2] || 0]);
    const clipped = projectClippedBboxEnu(cam, baseEnu, v.heading_deg, [lenM, widM, hgtM], width, height);
    if (!clipped) {
      const { camPts } = boxCornersEnuAndCam(cam, baseEnu, v.heading_deg, [lenM, widM, hgtM]);
      if (camPts.every((p) => p[2] <= cam.near_m)) {
        counts.behind += 1;
        results.push({ id: v.id, type_id: v.type_id, visibility: 'BEHIND_CAMERA', distance_m: Number(dist.toFixed(2)), depth_m: Number(proj.depth_m.toFixed(2)) });
      } else {
        counts.outside_frustum += 1;
        results.push({ id: v.id, type_id: v.type_id, visibility: 'OUTSIDE_FRUSTUM', distance_m: Number(dist.toFixed(2)), depth_m: Number(proj.depth_m.toFixed(2)) });
      }
      continue;
    }
    if (!geometryAvailable || blockerTiles === null) {
      counts.unknown += 1;
      results.push({ id: v.id, type_id: v.type_id, visibility: 'UNKNOWN', distance_m: Number(dist.toFixed(2)), depth_m: Number(proj.depth_m.toFixed(2)), reason: 'SCENE_GEOMETRY_UNAVAILABLE' });
      continue;
    }

    // Ray-triangle occlusion test in ECEF (use visible centroid if center is behind near_m)
    let rayEnu: Tuple3 = relEnu;
    if (proj.depth_m <= cam.near_m) {
      const { enuPts, camPts } = boxCornersEnuAndCam(cam, baseEnu, v.heading_deg, [lenM, widM, hgtM]);
      const front = enuPts.filter((_, i) => camPts[i][2] > cam.near_m);
      if (front.length) {
        rayEnu = [
          front.reduce((s, p) => s + p[0], 0) / front.length,
          front.reduce((s, p) => s + p[1], 0) / front.length,
          front.reduce((s, p) => s + p[2], 0) / front.length,
        ];
      }
    }
    const rayDirEcef = enuVecToEcef(cam.position_wgs84, rayEnu);
    const rLen = Math.hypot(rayDirEcef[0], rayDirEcef[1], rayDirEcef[2]);
    const dirEcef: Tuple3 = [rayDirEcef[0] / Math.max(EPS, rLen), rayDirEcef[1] / Math.max(EPS, rLen), rayDirEcef[2] / Math.max(EPS, rLen)];
    const hit = raycastBlockerTiles(camEcef, dirEcef, cam.near_m, Math.max(cam.near_m, rLen - 0.6), relevantTiles);
    if (hit) {
      counts.occluded += 1;
      results.push({
        id: v.id,
        type_id: v.type_id,
        visibility: 'OCCLUDED',
        distance_m: Number(dist.toFixed(2)),
        depth_m: Number(proj.depth_m.toFixed(2)),
        blocker_distance_m: Number(hit.t.toFixed(2)),
        blocker_id: hit.tilePath,
      });
      continue;
    }

    const [u0, v0, u1, v1] = clipped.bbox_uv;
    const det: TargetVisibilityResult = {
      id: v.id,
      type_id: v.type_id,
      visibility: 'VISIBLE',
      distance_m: Number(dist.toFixed(2)),
      depth_m: Number(proj.depth_m.toFixed(2)),
      center_uv: proj.uv
        ? [Number(proj.uv[0].toFixed(4)), Number(proj.uv[1].toFixed(4))]
        : [Number(((u0 + u1) * 0.5).toFixed(4)), Number(((v0 + v1) * 0.5).toFixed(4))],
      bbox_uv: [u0, v0, u1, v1],
      bbox_px: [Number((u0 * width).toFixed(1)), Number((v0 * height).toFixed(1)), Number((u1 * width).toFixed(1)), Number((v1 * height).toFixed(1))],
      perception_source: 'SIMULATED_CAMERA_PROJECTION',
    };
    counts.visible += 1;
    detections.push(det);
    results.push(det);
  }

  return {
    camera_id: cam.camera_id,
    mode: cam.mode,
    availability: cam.availability,
    reason: cam.reason,
    observation_class: cam.mode === 'FIXED_CCTV' ? 'FIXED_SENSOR_OBSERVATION' : 'UAV_SENSOR_OBSERVATION',
    perception_source: 'SIMULATED_CAMERA_PROJECTION',
    timestamp_sim_ms: cam.timestamp_sim_ms,
    geometry_available: geometryAvailable,
    blocker_tiles_checked: relevantTiles.length,
    detections,
    results,
    counts,
    coverage: {
      nominal_polygon_enu: nominalPoly,
      visible_polygon_enu: visiblePoly,
      nominal_area_m2: Number(nomArea.toFixed(1)),
      visible_area_m2: Number(visArea.toFixed(1)),
      occluded_fraction: occFrac == null ? null : Number(occFrac.toFixed(3)),
    },
  };
}
