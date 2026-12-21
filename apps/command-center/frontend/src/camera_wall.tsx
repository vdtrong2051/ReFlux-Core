/**
 * OC-06F.3 — Shared-Scene Multi-Stream Camera Wall (1 / 4 / 9 simultaneous live views).
 *
 * Architecture:
 *   - ONE single CesiumJS 1.133.0 WebGL Viewer (`requestRenderMode: true`, 1 WebGL context)
 *   - ONE shared compiled `/scene/*` geometry primitive pool + bounded ref-counted blocker cache
 *   - ONE shared authoritative `SessionClient` WS V2 subscription (zero per-tile WS clients)
 *   - Per-stream state (`stream_key = run_id|map_revision|camera_id|mode`) with explicit lifecycle
 *     (`UNAVAILABLE -> INITIALIZING -> ACTIVE -> PAUSED -> DISPOSED`), independent pose, frustum,
 *     ray-triangle occlusion, SVG perception overlay, retained 2D canvas buffer, and FPS metrics
 *   - Adaptive fair round-robin render scheduler prioritizing focused camera while avoiding starvation
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import type { SignalStateV2, UavStateV2, VehiclePoseV2 } from '../../../../shared/contracts/session_v1';
import {
  computeObservationFreshnessS,
  decodeBlockerTile,
  evaluateVirtualCamera,
  mergeObservationPacket,
  resolveVirtualCameraPose,
  type CameraMode,
  type CandidateVehicleInput,
  type ObservationStatus,
  type PoseSource,
  type SceneBlockerTile,
  type SelectedObservationRecord,
  type Tuple3,
  type VirtualCamSelectedDevice,
  type VirtualCameraEvaluation,
  type VirtualCameraPose,
} from '../../../../shared/camera/virtual_camera';

export type WallLayout = 1 | 4 | 9;
export type StreamLifecycle = 'UNAVAILABLE' | 'INITIALIZING' | 'ACTIVE' | 'PAUSED' | 'DISPOSED';

const QA_HOOKS_ENABLED = Boolean(import.meta.env.DEV || import.meta.env.VITE_REFLUX_QA === '1');

const TILE_COLORS: Record<string, string> = {
  roads: '#374151',
  junctions: '#374151',
  markings: '#f8fafc',
  structures: '#cbd5e1',
  terrain: '#c7d0b8',
  buildings: '#e6dfd3',
  water: '#5b9ab8',
  green: '#7da168',
  overview_roads: '#1e293b',
  overview_terrain: '#cfd6c1',
};

const VEH_MODELS: Record<string, string> = {
  passenger: '/assets/car-kit/Models/GLB format/sedan.glb',
  car: '/assets/car-kit/Models/GLB format/sedan.glb',
  suv: '/assets/car-kit/Models/GLB format/suv.glb',
  motorcycle: '/assets/visual_v2/scooter.glb',
  bus: '/assets/visual_v2/bus.glb',
  truck: '/assets/visual_v2/truck.glb',
};

const MAX_CACHED_SCENE_TILES = 140;
const MAX_CACHED_BLOCKER_TILES = 80;
const INTERVAL_RING_SIZE = 120;

interface SceneTileMeta {
  path: string;
  layer: string;
  origin: Tuple3;
  radius: number;
  triangles: number;
}

interface SceneManifest {
  map_key?: string;
  native_revision: string;
  network_sha256: string;
  revision: string;
  tiles: SceneTileMeta[];
}

export interface StreamRuntimeStats {
  streamKey: string;
  slotIndex: number;
  cameraId: string;
  mode: CameraMode;
  lifecycle: StreamLifecycle;
  availability: string;
  reason: string;
  renderWidth: number;
  renderHeight: number;
  renderCount: number;
  effectiveFps: number;
  lastRenderedWallMs: number;
  lastReceivedAtMs: number | null;
  lastFrameSimMs: number | null;
  lastTelemetrySimMs: number | null;
  observationSampleSimMs: number | null;
  deviceStateSimMs: number | null;
  uavPoseSimMs: number | null;
  observationStatus: ObservationStatus;
  observationReason: string | null;
  poseSource: PoseSource;
  freshnessS: number | null;
  maxFreezeMs: number;
  intervalsMs: number[];
  frameTimestampsWallMs: number[];
  freshnessSamples: number[];
  isFrozen: boolean;
  pose: VirtualCameraPose | null;
  evaluation: VirtualCameraEvaluation | null;
}

export interface WallSlotConfig {
  cameraId: string;
  mode: CameraMode;
}

let cesiumPromise: Promise<any> | null = null;
function loadCesium(): Promise<any> {
  if ((window as any).Cesium) return Promise.resolve((window as any).Cesium);
  if (cesiumPromise) return cesiumPromise;
  cesiumPromise = new Promise((resolve, reject) => {
    if (!document.querySelector('link[data-reflux-cesium-css]')) {
      const link = document.createElement('link');
      link.rel = 'stylesheet';
      link.href = '/cesium/Widgets/widgets.css';
      link.setAttribute('data-reflux-cesium-css', '1');
      document.head.appendChild(link);
    }
    const script = document.createElement('script');
    script.src = '/cesium/Cesium.js';
    script.async = true;
    script.onload = () => ((window as any).Cesium ? resolve((window as any).Cesium) : reject(new Error('CESIUM_GLOBAL_MISSING')));
    script.onerror = () => reject(new Error('CESIUM_LOAD_FAILED'));
    document.head.appendChild(script);
  });
  return cesiumPromise;
}

function tileRenderDims(layout: WallLayout, isFocused: boolean): [number, number] {
  if (isFocused || layout === 1) return [960, 540];
  if (layout === 4) return [640, 360];
  return [480, 270];
}

function percentile(arr: number[], p: number): number | null {
  if (!arr.length) return null;
  const s = [...arr].sort((a, b) => a - b);
  const idx = Math.min(s.length - 1, Math.max(0, Math.ceil((p / 100) * s.length) - 1));
  return Number(s[idx].toFixed(2));
}

export function CameraWall({
  devices,
  layout,
  onLayoutChange,
  vehicles,
  uavs,
  signals,
  observations,
  connectionState,
  lastReceivedAtMs,
  runId,
  mapId,
  mapRevision,
  simulationMs,
  preferredCameraId,
  preferredMode,
  showCoverageMinimap,
  onSelectForMap,
}: {
  devices: VirtualCamSelectedDevice[];
  layout: WallLayout;
  onLayoutChange: (l: WallLayout) => void;
  vehicles: Map<string, VehiclePoseV2>;
  uavs: Map<string, UavStateV2>;
  signals: Map<string, SignalStateV2>;
  observations?: Array<Record<string, unknown>>;
  connectionState?: string;
  lastReceivedAtMs?: number | null;
  runId: string | null;
  mapId: string | null;
  mapRevision: string | null;
  simulationMs: number | null;
  preferredCameraId?: string | null;
  preferredMode?: CameraMode | null;
  showCoverageMinimap?: boolean;
  onSelectForMap?: (cameraId: string) => void;
}) {
  const [slots, setSlots] = useState<WallSlotConfig[]>([]);
  const [focusedSlot, setFocusedSlot] = useState<number | null>(null);
  const [hudTick, setHudTick] = useState(0);
  const [webglLost, setWebglLost] = useState(false);
  const [cesiumReady, setCesiumReady] = useState(false);
  const [cesiumError, setCesiumError] = useState<string | null>(null);

  const webglHostRef = useRef<HTMLDivElement | null>(null);
  const tileCanvasRefs = useRef<Map<number, HTMLCanvasElement>>(new Map());
  const viewerRef = useRef<any>(null);
  const primitivesRef = useRef<any>(null);
  const manifestRef = useRef<SceneManifest | null>(null);
  const loadedRevRef = useRef<string | null>(null);
  const serialRef = useRef(0);

  // Bounded ref-counted scene & blocker tile caches (single shared copy across all 1/4/9 views!)
  const sceneTilesRef = useRef<Map<string, { prim: any; lastUsed: number; refCount: number }>>(new Map());
  const blockerTilesRef = useRef<Map<string, { tile: SceneBlockerTile; lastUsed: number }>>(new Map());
  const loadingTilesRef = useRef<Set<string>>(new Set());
  const vehEntitiesRef = useRef<Map<string, any>>(new Map());
  const uavEntitiesRef = useRef<Map<string, any>>(new Map());
  const lastVehMapRef = useRef<Map<string, VehiclePoseV2> | null>(null);
  const lastUavMapRef = useRef<Map<string, UavStateV2> | null>(null);

  // Per-stream stats, latest-valid observation cache & scheduler state
  const streamsRef = useRef<Map<number, StreamRuntimeStats>>(new Map());
  const latestObsRef = useRef<Map<string, SelectedObservationRecord>>(new Map());
  const rrCursorRef = useRef(0);
  const webglContextCountRef = useRef(0);
  const totalBlitsRef = useRef(0);
  const renderDimsRef = useRef<[number, number]>([960, 540]);
  const lastOverlayResizeCheckRef = useRef(0);

  // Live props mirrored into refs for the rAF render scheduler
  const propsRef = useRef({ devices, layout, focusedSlot, vehicles, uavs, signals, observations: observations ?? [], connectionState: connectionState ?? 'disconnected', lastReceivedAtMs: lastReceivedAtMs ?? null, runId, mapId, mapRevision, simulationMs, slots });
  propsRef.current = { devices, layout, focusedSlot, vehicles, uavs, signals, observations: observations ?? [], connectionState: connectionState ?? 'disconnected', lastReceivedAtMs: lastReceivedAtMs ?? null, runId, mapId, mapRevision, simulationMs, slots };

  const deviceById = useMemo(() => {
    const m = new Map<string, VirtualCamSelectedDevice>();
    for (const d of devices) m.set(d.device_id, d);
    return m;
  }, [devices]);

  // Populate/update default distinct camera slots when mapRevision or devices list changes.
  // Preserve explicit user slot selections (including viewing FPV + Nadir of the same UAV in two slots!).
  useEffect(() => {
    if (!devices.length) return;
    setSlots((prev) => {
      const validIds = new Set(devices.map((d) => d.device_id));
      const fixed = devices.filter((d) => d.device_type === 'FIXED_CAMERA');
      const ordered = [...fixed, ...devices.filter((d) => d.device_type !== 'FIXED_CAMERA')];
      const next: WallSlotConfig[] = [];
      const used = new Set<string>();
      for (let i = 0; i < 9; i++) {
        const existing = prev[i];
        if (existing && validIds.has(existing.cameraId)) {
          next.push(existing);
          used.add(existing.cameraId);
          continue;
        }
        const pick = ordered.find((d) => !used.has(d.device_id)) ?? ordered[i % ordered.length];
        used.add(pick.device_id);
        next.push({
          cameraId: pick.device_id,
          mode: pick.device_type === 'UAV_CAMERA' ? 'UAV_FPV' : 'FIXED_CCTV',
        });
      }
      return next;
    });
  }, [devices, mapRevision]);

  // Sync slot 0 ONLY when preferredCameraId/preferredMode/layout actually changes (never overwrite on poll refreshes!)
  const lastPreferredKeyRef = useRef<string>('');
  useEffect(() => {
    const key = `${layout}|${preferredCameraId ?? ''}|${preferredMode ?? ''}`;
    if (!preferredCameraId || layout !== 1 || key === lastPreferredKeyRef.current) return;
    const dev = deviceById.get(preferredCameraId);
    if (!dev) return;
    lastPreferredKeyRef.current = key;
    const mode: CameraMode = dev.device_type === 'FIXED_CAMERA'
      ? 'FIXED_CCTV'
      : (preferredMode && preferredMode !== 'FIXED_CCTV' ? preferredMode : 'UAV_FPV');
    setSlots((prev) => {
      const next = prev.length ? [...prev] : [{ cameraId: preferredCameraId, mode }];
      if (next[0]?.cameraId === preferredCameraId && next[0]?.mode === mode) return prev;
      next[0] = { cameraId: preferredCameraId, mode };
      return next;
    });
  }, [preferredCameraId, preferredMode, layout, deviceById]);

  // Clear focused slot, stale stream stats & cross-run observation cache on map/run switch
  useEffect(() => {
    setFocusedSlot(null);
    streamsRef.current.clear();
    latestObsRef.current.clear();
    rrCursorRef.current = 0;
  }, [mapRevision, runId]);

  // Mount ONE shared Cesium WebGL viewer for the entire Camera Wall
  useEffect(() => {
    let alive = true;
    loadCesium()
      .then((C) => {
        if (!alive || !webglHostRef.current || viewerRef.current) return;
        const viewer = new C.Viewer(webglHostRef.current, {
          scene3DOnly: true,
          sceneMode: C.SceneMode.SCENE3D,
          animation: false,
          timeline: false,
          baseLayer: false,
          baseLayerPicker: false,
          geocoder: false,
          homeButton: false,
          sceneModePicker: false,
          navigationHelpButton: false,
          fullscreenButton: false,
          infoBox: false,
          selectionIndicator: false,
          terrainProvider: new C.EllipsoidTerrainProvider(),
          requestRenderMode: true,
          maximumRenderTimeChange: Infinity,
          contextOptions: { webgl: { preserveDrawingBuffer: true } },
        });
        const scene = viewer.scene;
        scene.globe.show = false;
        scene.fog.enabled = false;
        if (scene.skyBox) scene.skyBox.show = false;
        if (scene.skyAtmosphere) scene.skyAtmosphere.show = false;
        if (scene.sun) scene.sun.show = false;
        if (scene.moon) scene.moon.show = false;
        scene.backgroundColor = C.Color.fromCssColorString('#d4e0ea');
        viewer.clock.shouldAnimate = false;
        scene.canvas.addEventListener('webglcontextlost', () => setWebglLost(true));
        scene.canvas.addEventListener('webglcontextrestored', () => setWebglLost(false));
        primitivesRef.current = scene.primitives.add(new C.PrimitiveCollection());
        viewerRef.current = viewer;
        webglContextCountRef.current = 1;
        setCesiumReady(true);
      })
      .catch((err) => {
        if (alive) setCesiumError(String(err));
      });
    return () => {
      alive = false;
      serialRef.current += 1;
      for (const s of streamsRef.current.values()) s.lifecycle = 'DISPOSED';
      streamsRef.current.clear();
      if (viewerRef.current && !viewerRef.current.isDestroyed()) {
        viewerRef.current.destroy();
      }
      viewerRef.current = null;
      primitivesRef.current = null;
      sceneTilesRef.current.clear();
      blockerTilesRef.current.clear();
      loadingTilesRef.current.clear();
      vehEntitiesRef.current.clear();
      uavEntitiesRef.current.clear();
      webglContextCountRef.current = 0;
      if (QA_HOOKS_ENABLED) delete (window as any).__refluxCameraWall;
    };
  }, []);

  // Load/reset shared scene manifest on mapRevision change
  useEffect(() => {
    if (!cesiumReady || !viewerRef.current || !mapRevision) return;
    if (loadedRevRef.current === mapRevision && manifestRef.current) return;
    loadedRevRef.current = mapRevision;
    const mySerial = ++serialRef.current;

    const viewer = viewerRef.current;
    primitivesRef.current?.removeAll?.();
    viewer.entities.removeAll();
    sceneTilesRef.current.clear();
    blockerTilesRef.current.clear();
    loadingTilesRef.current.clear();
    vehEntitiesRef.current.clear();
    uavEntitiesRef.current.clear();
    lastVehMapRef.current = null;
    lastUavMapRef.current = null;
    manifestRef.current = null;

    fetch(`/scene/scene.json?t=${encodeURIComponent(mapRevision)}`, { credentials: 'same-origin' })
      .then((r) => {
        if (!r.ok) throw new Error(`SCENE_HTTP_${r.status}`);
        return r.json();
      })
      .then((m: SceneManifest) => {
        if (mySerial !== serialRef.current || !viewerRef.current || viewerRef.current.isDestroyed()) return;
        manifestRef.current = m;
        setCesiumError(null);
      })
      .catch((err) => {
        if (mySerial === serialRef.current) setCesiumError(`Không tải được scene: ${String(err)}`);
      });
  }, [cesiumReady, mapRevision]);

  // Helper: ensure tiles within radius of active cameras are loaded (shared LRU bounded cache)
  const ensureTilesForCameras = (poses: VirtualCameraPose[]) => {
    const manifest = manifestRef.current;
    const viewer = viewerRef.current;
    const C = (window as any).Cesium;
    if (!manifest || !viewer || viewer.isDestroyed() || !C) return;
    if (manifest.native_revision !== propsRef.current.mapRevision) return;
    const mySerial = serialRef.current;
    const now = performance.now();

    const needed = new Set<string>();
    for (const p of poses) {
      if (p.availability !== 'AVAILABLE') continue;
      const center = C.Cartesian3.fromDegrees(p.position_wgs84[0], p.position_wgs84[1], p.position_wgs84[2]);
      const rad = Math.max(140, p.far_m * 1.35);
      for (const t of manifest.tiles) {
        if (t.layer.startsWith('overview_')) continue;
        const d = C.Cartesian3.distance(new C.Cartesian3(...t.origin), center) - t.radius;
        if (d <= rad) needed.add(t.path);
      }
    }

    // Update ref counts and lastUsed
    for (const [k, rec] of sceneTilesRef.current) {
      rec.refCount = needed.has(k) ? 1 : 0;
      if (rec.refCount > 0) rec.lastUsed = now;
    }

    // Evict LRU unreferenced tiles beyond cache cap
    if (sceneTilesRef.current.size > MAX_CACHED_SCENE_TILES) {
      const evictable = Array.from(sceneTilesRef.current.entries())
        .filter(([, rec]) => rec.refCount === 0)
        .sort((a, b) => a[1].lastUsed - b[1].lastUsed);
      for (const [k, rec] of evictable) {
        if (sceneTilesRef.current.size <= MAX_CACHED_SCENE_TILES) break;
        primitivesRef.current?.remove(rec.prim);
        sceneTilesRef.current.delete(k);
        blockerTilesRef.current.delete(k);
      }
    }
    if (blockerTilesRef.current.size > MAX_CACHED_BLOCKER_TILES) {
      const evB = Array.from(blockerTilesRef.current.entries()).sort((a, b) => a[1].lastUsed - b[1].lastUsed);
      for (const [k] of evB) {
        if (blockerTilesRef.current.size <= MAX_CACHED_BLOCKER_TILES) break;
        if (!needed.has(k)) blockerTilesRef.current.delete(k);
      }
    }

    const toFetch = manifest.tiles
      .filter((t) => needed.has(t.path) && !sceneTilesRef.current.has(t.path) && !loadingTilesRef.current.has(t.path))
      .slice(0, 12); // bounded concurrency per scheduling pass

    if (!toFetch.length) return;
    const rev = encodeURIComponent(manifest.native_revision);
    for (const t of toFetch) {
      loadingTilesRef.current.add(t.path);
      fetch(`/scene/${t.path}?r=${rev}`, { credentials: 'same-origin' })
        .then((r) => (r.ok ? r.arrayBuffer() : null))
        .then((buf) => {
          if (!buf || mySerial !== serialRef.current || !viewerRef.current || viewerRef.current.isDestroyed()) return;
          if (t.layer === 'buildings' || t.layer === 'structures') {
            const bt = decodeBlockerTile(t, buf);
            if (bt) blockerTilesRef.current.set(t.path, { tile: bt, lastUsed: performance.now() });
          }
          const dv = new DataView(buf);
          const n = dv.getUint32(0, true);
          const idxCount = dv.getUint32(4, true);
          if (!n || idxCount % 3 || buf.byteLength !== 8 + n * 12 + idxCount * 4) return;
          const pos = new Float64Array(new Float32Array(buf, 8, n * 3));
          const ind = new Uint32Array(buf, 8 + n * 12, idxCount);
          const geom = new C.Geometry({
            attributes: {
              position: new C.GeometryAttribute({
                componentDatatype: C.ComponentDatatype.DOUBLE,
                componentsPerAttribute: 3,
                values: pos,
              }),
            },
            indices: ind,
            primitiveType: C.PrimitiveType.TRIANGLES,
            boundingSphere: new C.BoundingSphere(C.Cartesian3.ZERO, t.radius),
          });
          const shaded = t.layer === 'buildings' || t.layer === 'structures';
          if (shaded) C.GeometryPipeline.computeNormal(geom);
          const prim = new C.Primitive({
            geometryInstances: new C.GeometryInstance({
              geometry: geom,
              attributes: {
                color: C.ColorGeometryInstanceAttribute.fromColor(C.Color.fromCssColorString(TILE_COLORS[t.layer] ?? '#94a3b8')),
              },
            }),
            appearance: new C.PerInstanceColorAppearance({
              flat: !shaded,
              closed: false,
              translucent: false,
              faceForward: true,
            }),
            modelMatrix: C.Matrix4.fromTranslation(new C.Cartesian3(...t.origin)),
            asynchronous: false,
            allowPicking: false,
          });
          primitivesRef.current?.add(prim);
          sceneTilesRef.current.set(t.path, { prim, lastUsed: performance.now(), refCount: 1 });
        })
        .catch(() => { /* ignore transient fetch abort */ })
        .finally(() => {
          loadingTilesRef.current.delete(t.path);
        });
    }
  };

  // Sync shared dynamic vehicles & UAV entities onto the single viewer once per telemetry update
  const syncSharedEntities = (vehMap: Map<string, VehiclePoseV2>, uavMap: Map<string, UavStateV2>) => {
    const viewer = viewerRef.current;
    const C = (window as any).Cesium;
    if (!viewer || viewer.isDestroyed() || !C) return;

    if (lastVehMapRef.current !== vehMap) {
      lastVehMapRef.current = vehMap;
      const seen = new Set<string>();
      for (const [id, v] of vehMap) {
        if (!v.position || v.position.length < 2) continue;
        seen.add(id);
        const pos = C.Cartesian3.fromDegrees(v.position[0], v.position[1], v.position[2] ?? 0);
        const ori = C.Transforms.headingPitchRollQuaternion(pos, new C.HeadingPitchRoll(C.Math.toRadians((v.heading_deg ?? 0) - 90), 0, 0));
        const vClass = v.type_id === 'car' ? 'passenger' : v.type_id;
        const uri = vClass === 'passenger' && /[048]$/.test(id) ? VEH_MODELS.suv : (VEH_MODELS[vClass] ?? VEH_MODELS.passenger);
        let ent = vehEntitiesRef.current.get(id);
        if (!ent) {
          ent = viewer.entities.add({ id: `cw-veh-${id}`, position: pos, orientation: ori, model: { uri, scale: 1, minimumPixelSize: 8 } });
          vehEntitiesRef.current.set(id, ent);
        } else {
          ent.position = pos;
          ent.orientation = ori;
        }
      }
      for (const [id, ent] of vehEntitiesRef.current) {
        if (!seen.has(id)) { viewer.entities.remove(ent); vehEntitiesRef.current.delete(id); }
      }
    }

    if (lastUavMapRef.current !== uavMap) {
      lastUavMapRef.current = uavMap;
      const seen = new Set<string>();
      for (const [uid, u] of uavMap) {
        if (!u.position || u.position.length < 3) continue;
        seen.add(uid);
        const pos = C.Cartesian3.fromDegrees(u.position[0], u.position[1], Math.max(0.5, u.position[2]));
        let ent = uavEntitiesRef.current.get(uid);
        if (!ent) {
          ent = viewer.entities.add({ id: `cw-uav-${uid}`, position: pos, model: { uri: '/assets/visual_v2/quadcopter.glb', scale: 1, minimumPixelSize: 18 } });
          uavEntitiesRef.current.set(uid, ent);
        } else {
          ent.position = pos;
        }
      }
      for (const [uid, ent] of uavEntitiesRef.current) {
        if (!seen.has(uid)) { viewer.entities.remove(ent); uavEntitiesRef.current.delete(uid); }
      }
    }
  };

  // Adaptive Fair Render Scheduler (ONE rAF loop driving 1 / 4 / 9 independent streams on 1 WebGL context!)
  useEffect(() => {
    if (!cesiumReady) return;
    let rafId = 0;
    let lastHudPush = 0;
    let lastHudSimMs: number | null = null;
    let lastTileCheck = 0;

    const tick = () => {
      const viewer = viewerRef.current;
      const C = (window as any).Cesium;
      if (!viewer || viewer.isDestroyed() || !C) return;

      const pr = propsRef.current;
      const nowWall = performance.now();
      const visibleIndices = pr.focusedSlot !== null
        ? [pr.focusedSlot]
        : Array.from({ length: pr.layout }, (_, i) => i);

      const [rw, rh] = tileRenderDims(pr.layout, pr.focusedSlot !== null);
      if (renderDimsRef.current[0] !== rw || renderDimsRef.current[1] !== rh || nowWall - lastOverlayResizeCheckRef.current > 2000) {
        renderDimsRef.current = [rw, rh];
        lastOverlayResizeCheckRef.current = nowWall;
        if (webglHostRef.current) {
          webglHostRef.current.style.width = `${rw}px`;
          webglHostRef.current.style.height = `${rh}px`;
        }
        viewer.resize();
      }

      // Dispose/pause streams no longer in active visible layout
      const visibleSet = new Set(visibleIndices);
      for (const [idx, rec] of streamsRef.current) {
        if (!visibleSet.has(idx)) {
          rec.lifecycle = 'PAUSED';
        }
      }

      syncSharedEntities(pr.vehicles, pr.uavs);

      // Build candidate vehicle array once per tick (shared across ALL cameras!)
      const candidates: CandidateVehicleInput[] = [];
      for (const [id, v] of pr.vehicles) {
        if (!v.position || v.position.length < 2) continue;
        candidates.push({
          id,
          type_id: String(v.type_id ?? 'passenger'),
          geo: [v.position[0], v.position[1], v.position[2] ?? 0],
          heading_deg: Number(v.heading_deg ?? 0),
          speed_mps: Number(v.speed_mps ?? 0),
        });
      }

      // Merge incoming observation packets monotonically (never overwrite newer with older; validate run_id!)
      for (const o of pr.observations) {
        mergeObservationPacket(latestObsRef.current, o, pr.runId, pr.mapRevision, pr.lastReceivedAtMs ?? Date.now());
      }

      // Resolve poses for all visible slots (zero fabricated coordinates, orientation, timestamps, or default ONLINE)
      const activePoses: Array<{
        idx: number;
        pose: VirtualCameraPose;
        dev: VirtualCamSelectedDevice;
        mode: CameraMode;
        obsRec: SelectedObservationRecord | null;
        uavPoseSimMs: number | null;
        deviceStateSimMs: number | null;
        poseSource: PoseSource;
      }> = [];
      for (const idx of visibleIndices) {
        const slot = pr.slots[idx];
        const dev = slot ? pr.devices.find((d) => d.device_id === slot.cameraId) : undefined;
        if (!slot || !dev) continue;
        const mode: CameraMode = dev.device_type === 'FIXED_CAMERA' ? 'FIXED_CCTV' : (slot.mode === 'FIXED_CCTV' ? 'UAV_FPV' : slot.mode);
        const liveUav = dev.parent_device_id ? pr.uavs.get(dev.parent_device_id) : undefined;
        const uavPoseSimMs = liveUav && typeof (liveUav as any).last_sim_ms === 'number' ? Number((liveUav as any).last_sim_ms) : null;
        const parentUav = liveUav && liveUav.position && liveUav.position.length >= 3
          ? {
              uav_id: dev.parent_device_id!,
              geo: [liveUav.position[0], liveUav.position[1], liveUav.position[2]] as Tuple3,
              heading_deg: Number((liveUav as any).heading_deg ?? 0),
              state: String(liveUav.state ?? 'UNKNOWN'),
              connectivity_state: (liveUav as any).connectivity_state ? String((liveUav as any).connectivity_state) : 'UNKNOWN',
              last_sim_ms: uavPoseSimMs,
            }
          : null;
        const cfgGeo: Tuple3 | null =
          dev.geo && dev.geo.length >= 3 && Number.isFinite(dev.geo[0]) && Number.isFinite(dev.geo[1]) && Number.isFinite(dev.geo[2])
            ? [dev.geo[0], dev.geo[1], dev.geo[2]]
            : null;
        const cfgOri: Tuple3 | null =
          dev.orientation_deg && dev.orientation_deg.length >= 2 && Number.isFinite(dev.orientation_deg[0]) && Number.isFinite(dev.orientation_deg[1])
            ? [dev.orientation_deg[0], dev.orientation_deg[1], Number.isFinite(dev.orientation_deg[2]) ? dev.orientation_deg[2] : 0]
            : null;
        const poseSource: PoseSource = mode !== 'FIXED_CCTV'
          ? (parentUav ? 'RUNTIME_UAV' : 'UNAVAILABLE')
          : (cfgGeo && cfgOri ? (dev.pose_source ?? 'CONFIGURED') : 'UNAVAILABLE');

        const obsRec = latestObsRef.current.get(dev.device_id) ?? null;
        // Strict timestamp separation: NEVER substitute UAV pose timestamp or device heartbeat for observation timestamp!
        const authObsSampleSimMs = obsRec ? obsRec.sample_sim_ms : null;
        const deviceStateSimMs = typeof dev.timestamp_sim_ms === 'number' && Number.isFinite(dev.timestamp_sim_ms) ? dev.timestamp_sim_ms : null;

        // Effective connectivity: respect live device connectivity; a newer UNAVAILABLE observation also signals OFFLINE/UNAVAILABLE
        const effConn = dev.connectivity_state ?? 'UNKNOWN';

        const pose = resolveVirtualCameraPose({
          camera_id: dev.device_id,
          device_type: dev.device_type,
          mode,
          run_id: pr.runId,
          map_id: pr.mapId,
          map_revision: pr.mapRevision,
          parent_uav_id: dev.parent_device_id ?? null,
          configured_geo: cfgGeo,
          configured_orientation_deg: cfgOri,
          fov_h_deg: dev.fov_h_deg,
          range_m: dev.range_m,
          aspect: rw / rh,
          connectivity_state: effConn,
          now_sim_ms: pr.simulationMs,
          sample_sim_ms: authObsSampleSimMs,
          parent_uav: parentUav,
        });
        activePoses.push({ idx, pose, dev, mode, obsRec, uavPoseSimMs, deviceStateSimMs, poseSource });
      }

      // Periodically ensure shared scene tiles & blocker meshes are loaded for all active cameras
      if (nowWall - lastTileCheck > 400) {
        lastTileCheck = nowWall;
        ensureTilesForCameras(activePoses.map((x) => x.pose));
      }

      const geomAvail = sceneTilesRef.current.size > 0;
      const blockersArr = geomAvail ? Array.from(blockerTilesRef.current.values()).map((x) => x.tile) : null;

      // Schedule fairly: focused first, else round-robin within a 14ms per-rAF frame budget
      const budgetMs = 14.0;
      const tStart = performance.now();
      const maxPerTick = pr.focusedSlot !== null || pr.layout === 1 ? 1 : (pr.layout === 4 ? 4 : 5);
      let renderedThisTick = 0;

      for (let step = 0; step < activePoses.length && renderedThisTick < maxPerTick; step++) {
        if (renderedThisTick > 0 && performance.now() - tStart > budgetMs) break;
        const cursorIdx = (rrCursorRef.current + step) % activePoses.length;
        const item = activePoses[cursorIdx];
        const { idx, pose, mode, obsRec, uavPoseSimMs, deviceStateSimMs, poseSource } = item;
        const obsFreshnessS = computeObservationFreshnessS(pr.simulationMs, obsRec?.sample_sim_ms ?? null);
        const obsStatus: ObservationStatus = obsRec?.status ?? 'UNKNOWN';
        const obsReason = obsRec?.reason ?? null;
        const streamKey = `${pr.runId ?? 'none'}|${pr.mapRevision ?? 'none'}|${pose.camera_id}|${mode}`;

        let rec = streamsRef.current.get(idx);
        if (!rec || rec.streamKey !== streamKey) {
          rec = {
            streamKey,
            slotIndex: idx,
            cameraId: pose.camera_id,
            mode,
            lifecycle: pose.availability === 'AVAILABLE' ? 'INITIALIZING' : 'UNAVAILABLE',
            availability: pose.availability,
            reason: pose.reason,
            renderWidth: rw,
            renderHeight: rh,
            renderCount: 0,
            effectiveFps: 0,
            lastRenderedWallMs: 0,
            lastReceivedAtMs: pr.lastReceivedAtMs,
            lastFrameSimMs: null,
            lastTelemetrySimMs: obsRec?.sample_sim_ms ?? null,
            observationSampleSimMs: obsRec?.sample_sim_ms ?? null,
            deviceStateSimMs,
            uavPoseSimMs,
            observationStatus: obsStatus,
            observationReason: obsReason,
            poseSource,
            freshnessS: obsFreshnessS,
            maxFreezeMs: 0,
            intervalsMs: [],
            frameTimestampsWallMs: [],
            freshnessSamples: [],
            isFrozen: false,
            pose,
            evaluation: null,
          };
          streamsRef.current.set(idx, rec);
        }

        rec.availability = pose.availability;
        rec.reason = pose.reason;
        rec.pose = pose;
        rec.lastTelemetrySimMs = obsRec?.sample_sim_ms ?? null;
        rec.observationSampleSimMs = obsRec?.sample_sim_ms ?? null;
        rec.deviceStateSimMs = deviceStateSimMs;
        rec.uavPoseSimMs = uavPoseSimMs;
        rec.observationStatus = obsStatus;
        rec.observationReason = obsReason;
        rec.poseSource = poseSource;
        rec.freshnessS = obsFreshnessS;
        rec.renderWidth = rw;
        rec.renderHeight = rh;

        if (pose.availability !== 'AVAILABLE') {
          rec.lifecycle = 'UNAVAILABLE';
          rec.evaluation = evaluateVirtualCamera(pose, candidates, null, { geometryAvailable: false, width: rw, height: rh, coverageRays: 13 });
          continue;
        }

        const dstCanvas = tileCanvasRefs.current.get(idx);
        if (!dstCanvas) continue;
        if (dstCanvas.width !== rw) dstCanvas.width = rw;
        if (dstCanvas.height !== rh) dstCanvas.height = rh;

        // Hide own parent UAV temporarily so FPV/Nadir never self-occludes!
        const parentEnt = pose.parent_uav_id ? uavEntitiesRef.current.get(pose.parent_uav_id) : null;
        if (parentEnt) parentEnt.show = false;

        // Set shared Cesium camera to this stream's exact pose
        const dest = C.Cartesian3.fromDegrees(pose.position_wgs84[0], pose.position_wgs84[1], pose.position_wgs84[2]);
        viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
        viewer.camera.frustum.fov = C.Math.toRadians(pose.fov_h_deg);
        viewer.camera.frustum.near = pose.near_m;
        viewer.camera.frustum.far = Math.max(500, pose.far_m * 4);
        viewer.camera.setView({
          destination: dest,
          orientation: {
            heading: C.Math.toRadians(pose.orientation_deg[0]),
            pitch: C.Math.toRadians(pose.orientation_deg[1]),
            roll: C.Math.toRadians(pose.orientation_deg[2]),
          },
        });
        viewer.scene.render();

        const ctx2d = dstCanvas.getContext('2d');
        if (ctx2d) {
          ctx2d.drawImage(viewer.scene.canvas, 0, 0, rw, rh);
        }
        if (parentEnt) parentEnt.show = true;

        // Independent per-stream visibility, occlusion & projection
        rec.evaluation = evaluateVirtualCamera(pose, candidates, blockersArr, {
          geometryAvailable: geomAvail,
          width: rw,
          height: rh,
          coverageRays: pr.layout === 9 && pr.focusedSlot === null ? 13 : 21,
        });

        const tNow = performance.now();
        if (rec.lastRenderedWallMs > 0) {
          const dt = tNow - rec.lastRenderedWallMs;
          rec.intervalsMs.push(Number(dt.toFixed(2)));
          if (rec.intervalsMs.length > INTERVAL_RING_SIZE) rec.intervalsMs.shift();
          rec.maxFreezeMs = Math.max(rec.maxFreezeMs, dt);
          const avgDt = rec.intervalsMs.reduce((a, b) => a + b, 0) / rec.intervalsMs.length;
          rec.effectiveFps = avgDt > 0 ? Number((1000 / avgDt).toFixed(2)) : 0;
        }
        rec.lastRenderedWallMs = tNow;
        rec.lastReceivedAtMs = pr.lastReceivedAtMs;
        rec.lastFrameSimMs = pr.simulationMs;
        rec.frameTimestampsWallMs.push(Number(tNow.toFixed(2)));
        if (rec.frameTimestampsWallMs.length > INTERVAL_RING_SIZE) rec.frameTimestampsWallMs.shift();
        if (rec.freshnessS !== null && Number.isFinite(rec.freshnessS)) {
          rec.freshnessSamples.push(Number(rec.freshnessS.toFixed(4)));
          if (rec.freshnessSamples.length > INTERVAL_RING_SIZE) rec.freshnessSamples.shift();
        }
        rec.lifecycle = 'ACTIVE';
        rec.isFrozen = false;
        rec.renderCount += 1;
        totalBlitsRef.current += 1;
        renderedThisTick += 1;
      }
      if (activePoses.length > 0) {
        rrCursorRef.current = (rrCursorRef.current + Math.max(1, renderedThisTick)) % activePoses.length;
      }

      // Flush React SVG overlay immediately whenever simulation_ms advances (frame-locked bbox sync!)
      // and at ~5 Hz otherwise for FPS/status badges.
      if (pr.simulationMs !== lastHudSimMs || nowWall - lastHudPush > 200) {
        lastHudSimMs = pr.simulationMs;
        lastHudPush = nowWall;
        for (const idx of visibleIndices) {
          const rec = streamsRef.current.get(idx);
          if (rec && rec.lastRenderedWallMs > 0 && nowWall - rec.lastRenderedWallMs > 1200) {
            rec.isFrozen = true;
          }
        }
        setHudTick((x) => x + 1);
      }

      // QA verification hook — strictly gated off in production builds (zero mutable fault overrides)
      if (QA_HOOKS_ENABLED) {
        (window as any).__refluxCameraWall = {
          getState: () => {
            const curP = propsRef.current;
            const activeList = (curP.focusedSlot !== null ? [curP.focusedSlot] : Array.from({ length: curP.layout }, (_, i) => i))
              .map((i) => streamsRef.current.get(i))
              .filter((s): s is StreamRuntimeStats => Boolean(s))
              .map((s) => ({
                slotIndex: s.slotIndex,
                streamKey: s.streamKey,
                cameraId: s.cameraId,
                mode: s.mode,
                lifecycle: s.lifecycle,
                availability: s.availability,
                renderWidth: s.renderWidth,
                renderHeight: s.renderHeight,
                renderCount: s.renderCount,
                effectiveFps: s.effectiveFps,
                intervalP50Ms: percentile(s.intervalsMs, 50),
                intervalP95Ms: percentile(s.intervalsMs, 95),
                intervalMaxMs: percentile(s.intervalsMs, 100),
                maxFreezeMs: Number(s.maxFreezeMs.toFixed(1)),
                freshnessS: s.freshnessS,
                lastFrameSimMs: s.lastFrameSimMs,
                lastTelemetrySimMs: s.lastTelemetrySimMs,
                observationSampleSimMs: s.observationSampleSimMs,
                deviceStateSimMs: s.deviceStateSimMs,
                uavPoseSimMs: s.uavPoseSimMs,
                observationStatus: s.observationStatus,
                observationReason: s.observationReason,
                poseSource: s.poseSource,
                lastReceivedAtMs: s.lastReceivedAtMs,
                lastRenderedWallMs: Number(s.lastRenderedWallMs.toFixed(2)),
                isFrozen: s.isFrozen,
                pose: s.pose,
                counts: s.evaluation?.counts ?? null,
                detections: s.evaluation?.detections ?? [],
                coverage: s.evaluation?.coverage ?? null,
              }));
            const gl = viewer.scene?.canvas?.getContext?.('webgl2') || viewer.scene?.canvas?.getContext?.('webgl');
            const dbg = gl?.getExtension?.('WEBGL_debug_renderer_info');
            const renderer = dbg && gl ? String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL)) : 'UNAVAILABLE';
            return {
              runId: curP.runId,
              mapId: curP.mapId,
              mapRevision: curP.mapRevision,
              layout: curP.layout,
              focusedSlot: curP.focusedSlot,
              connectionState: curP.connectionState,
              webglContexts: webglContextCountRef.current,
              webglLost,
              webglRenderer: renderer,
              sharedSceneTiles: sceneTilesRef.current.size,
              sharedBlockerTiles: blockerTilesRef.current.size,
              sharedVehicleEntities: vehEntitiesRef.current.size,
              sharedUavEntities: uavEntitiesRef.current.size,
              totalBlits: totalBlitsRef.current,
              streams: activeList,
            };
          },
          resetCounters: () => {
            for (const rec of streamsRef.current.values()) {
              rec.renderCount = 0;
              rec.intervalsMs = [];
              rec.frameTimestampsWallMs = [];
              rec.freshnessSamples = [];
              rec.maxFreezeMs = 0;
              rec.effectiveFps = 0;
              rec.lastRenderedWallMs = 0;
            }
            totalBlitsRef.current = 0;
          },
          getRawStreamHistory: (idx: number) => {
            const rec = streamsRef.current.get(idx);
            if (!rec) return null;
            return {
              slotIndex: rec.slotIndex,
              cameraId: rec.cameraId,
              renderCount: rec.renderCount,
              intervalsMs: [...rec.intervalsMs],
              frameTimestampsWallMs: [...rec.frameTimestampsWallMs],
              freshnessSamples: [...rec.freshnessSamples],
              freshnessP95: percentile(rec.freshnessSamples, 95),
            };
          },
          getLiveVehiclePose: (vehicleId: string) => {
            const curP = propsRef.current;
            const v = curP.vehicles.get(vehicleId);
            if (!v || !v.position || v.position.length < 2) return null;
            return {
              id: vehicleId,
              type_id: String(v.type_id ?? 'passenger'),
              geo: [v.position[0], v.position[1], v.position[2] ?? 0],
              heading_deg: Number(v.heading_deg ?? 0),
              speed_mps: Number(v.speed_mps ?? 0),
              simulation_ms: curP.simulationMs,
            };
          },
          getAllLiveVehicles: () => {
            const curP = propsRef.current;
            const out: Array<{ id: string; type_id: string; geo: number[]; heading_deg: number; speed_mps: number }> = [];
            for (const [id, v] of curP.vehicles) {
              if (!v.position || v.position.length < 2) continue;
              out.push({ id, type_id: String(v.type_id ?? 'passenger'), geo: [v.position[0], v.position[1], v.position[2] ?? 0], heading_deg: Number(v.heading_deg ?? 0), speed_mps: Number(v.speed_mps ?? 0) });
            }
            return { simulation_ms: curP.simulationMs, vehicles: out };
          },
          getAllConfiguredCameras: () => {
            return propsRef.current.devices.map((d) => ({
              device_id: d.device_id,
              device_type: d.device_type,
              geo: d.geo,
              orientation_deg: d.orientation_deg,
              fov_h_deg: d.fov_h_deg,
              range_m: d.range_m,
              connectivity_state: d.connectivity_state ?? 'UNKNOWN',
            }));
          },
          getResourceStats: () => {
            const perfMem = (performance as any).memory;
            const ctx = viewer.scene?.context;
            return {
              primitives_count: viewer.scene?.primitives?.length ?? 0,
              shared_primitive_collection_count: primitivesRef.current?.length ?? 0,
              entities_count: viewer.entities?.values?.length ?? 0,
              scene_tiles_cached: sceneTilesRef.current.size,
              blocker_tiles_cached: blockerTilesRef.current.size,
              webgl_contexts: webglContextCountRef.current,
              gl_texture_cache_count: ctx?._textureCache?.numberOfItems ?? null,
              js_heap_used_mb: perfMem ? Number((perfMem.usedJSHeapSize / (1024 * 1024)).toFixed(2)) : null,
              js_heap_total_mb: perfMem ? Number((perfMem.totalJSHeapSize / (1024 * 1024)).toFixed(2)) : null,
            };
          },
          setSlotCamera: (idx: number, cameraId: string, mode?: CameraMode) => {
            setSlots((prev) => {
              const copy = [...prev];
              if (copy[idx]) copy[idx] = { cameraId, mode: mode ?? copy[idx].mode };
              return copy;
            });
          },
          getStreamOverlaySvgBoxes: (idx: number) => {
            const el = document.querySelector(`[data-wall-slot="${idx}"] svg[data-overlay="1"]`);
            if (!el) return [];
            return Array.from(el.querySelectorAll('rect[data-det-id]')).map((r) => ({
              id: r.getAttribute('data-det-id'),
              x: Number(r.getAttribute('x')),
              y: Number(r.getAttribute('y')),
              w: Number(r.getAttribute('width')),
              h: Number(r.getAttribute('height')),
            }));
          },
          evaluateSynthetic: (testPose: VirtualCameraPose, testVehicles: CandidateVehicleInput[], testBlockers: SceneBlockerTile[] | null, geomAvail: boolean, w = 1280, h = 720) =>
            evaluateVirtualCamera(testPose, testVehicles, testBlockers, { geometryAvailable: geomAvail, width: w, height: h }),
        };
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [cesiumReady]);

  const visibleIndices = focusedSlot !== null ? [focusedSlot] : Array.from({ length: layout }, (_, i) => i);
  const gridCols = focusedSlot !== null || layout === 1 ? 1 : (layout === 4 ? 2 : 3);
  const [rw, rh] = tileRenderDims(layout, focusedSlot !== null);

  // Force reference to hudTick so React updates badges/overlays smoothly at ~5 Hz
  void hudTick;

  return (
    <div className="cc-card" data-camera-wall="1" style={{ padding: 12, marginTop: 12 }}>
      {/* Shared hidden single Cesium WebGL renderer canvas */}
      <div
        ref={webglHostRef}
        style={{
          position: 'fixed',
          left: -9999,
          top: -9999,
          width: rw,
          height: rh,
          pointerEvents: 'none',
          opacity: 0,
        }}
        aria-hidden="true"
      />

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          <strong style={{ fontSize: 14 }}>Camera Wall 3D (Shared Scene)</strong>
          <button type="button" className={`cc-btn-sm${layout === 1 && focusedSlot === null ? ' active' : ''}`} onClick={() => { setFocusedSlot(null); onLayoutChange(1); }}>1 camera</button>
          <button type="button" className={`cc-btn-sm${layout === 4 && focusedSlot === null ? ' active' : ''}`} onClick={() => { setFocusedSlot(null); onLayoutChange(4); }}>2×2 (4)</button>
          <button type="button" className={`cc-btn-sm${layout === 9 && focusedSlot === null ? ' active' : ''}`} onClick={() => { setFocusedSlot(null); onLayoutChange(9); }}>3×3 (9)</button>
          {focusedSlot !== null && (
            <button type="button" className="cc-btn-sm" onClick={() => setFocusedSlot(null)}>Quay lại lưới {layout} camera</button>
          )}
        </div>
        <div style={{ display: 'flex', gap: 10, fontSize: 11.5, color: '#475569' }}>
          <span>WebGL ctx: <strong>{webglContextCountRef.current}</strong></span>
          <span>Tiles chung: <strong>{sceneTilesRef.current.size}</strong></span>
          <span>Blocker: <strong>{blockerTilesRef.current.size}</strong></span>
          <span>Luồng: <strong>{visibleIndices.length}</strong></span>
          <span>WS: <strong>{connectionState === 'connected' ? '1 (kết nối)' : connectionState === 'reconnecting' ? 'nối lại' : connectionState === 'stale' ? 'cũ' : '0 (ngắt)'}</strong></span>
        </div>
      </div>

      {cesiumError && <div className="cc-notice bad" style={{ marginBottom: 8 }}>{cesiumError}</div>}
      {webglLost && <div className="cc-notice bad" style={{ marginBottom: 8 }}>Mất ngữ cảnh WebGL — đang chờ phục hồi.</div>}

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: `repeat(${gridCols}, minmax(0, 1fr))`,
          gap: 8,
        }}
      >
        {visibleIndices.map((idx) => {
          const slot = slots[idx];
          const dev = slot ? deviceById.get(slot.cameraId) : undefined;
          const rec = streamsRef.current.get(idx);
          const ev = rec?.evaluation;
          const isUav = dev?.device_type === 'UAV_CAMERA';
          const statusLabel = !rec || rec.availability !== 'AVAILABLE'
            ? (rec?.availability ?? 'UNAVAILABLE')
            : rec.isFrozen
              ? 'ĐÓNG BĂNG'
              : 'TRỰC TIẾP';
          const statusClass = statusLabel === 'TRỰC TIẾP' ? 'ok' : statusLabel === 'ĐÓNG BĂNG' ? 'warn' : 'bad';

          return (
            <div
              key={idx}
              data-wall-slot={idx}
              style={{
                background: '#0f172a',
                border: '1px solid #334155',
                borderRadius: 6,
                overflow: 'hidden',
                display: 'flex',
                flexDirection: 'column',
              }}
            >
              {/* Tile Header */}
              <div style={{ display: 'flex', gap: 4, alignItems: 'center', justifyContent: 'space-between', padding: '4px 6px', background: '#1e293b', color: '#f8fafc', fontSize: 11 }}>
                <select
                  aria-label={`Chọn camera ô ${idx + 1}`}
                  value={slot?.cameraId ?? ''}
                  onChange={(e) => {
                    const nextId = e.target.value;
                    const nextDev = deviceById.get(nextId);
                    setSlots((prev) => {
                      const copy = [...prev];
                      copy[idx] = { cameraId: nextId, mode: nextDev?.device_type === 'UAV_CAMERA' ? 'UAV_FPV' : 'FIXED_CCTV' };
                      return copy;
                    });
                  }}
                  style={{ fontSize: 11, maxWidth: 145, background: '#0f172a', color: '#f8fafc', border: '1px solid #475569', borderRadius: 4, padding: '1px 4px' }}
                >
                  {devices.map((d) => (
                    <option key={d.device_id} value={d.device_id}>{d.device_id}</option>
                  ))}
                </select>
                <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
                  {isUav && (
                    <button
                      type="button"
                      onClick={() => setSlots((prev) => {
                        const copy = [...prev];
                        if (copy[idx]) copy[idx] = { ...copy[idx], mode: copy[idx].mode === 'UAV_NADIR' ? 'UAV_FPV' : 'UAV_NADIR' };
                        return copy;
                      })}
                      style={{ fontSize: 10, padding: '1px 5px', background: '#334155', color: '#e2e8f0', border: 'none', borderRadius: 3, cursor: 'pointer' }}
                    >
                      {slot?.mode === 'UAV_NADIR' ? 'Nadir' : 'FPV'}
                    </button>
                  )}
                  <span className={`cc-pill ${statusClass}`} style={{ fontSize: 9.5, padding: '1px 5px' }}>{statusLabel}</span>
                  <button
                    type="button"
                    title={focusedSlot === idx ? 'Thu nhỏ' : 'Phóng to'}
                    onClick={() => setFocusedSlot((cur) => (cur === idx ? null : idx))}
                    style={{ fontSize: 10, padding: '1px 5px', background: '#2563eb', color: '#fff', border: 'none', borderRadius: 3, cursor: 'pointer' }}
                  >
                    {focusedSlot === idx ? '⊡' : '⛶'}
                  </button>
                </div>
              </div>

              {/* Tile Canvas + SVG Perception Overlay */}
              <div style={{ position: 'relative', width: '100%', aspectRatio: '16 / 9', background: '#0f172a' }}>
                <canvas
                  ref={(el) => {
                    if (el) tileCanvasRefs.current.set(idx, el);
                    else tileCanvasRefs.current.delete(idx);
                  }}
                  width={rw}
                  height={rh}
                  style={{ width: '100%', height: '100%', display: 'block' }}
                />

                {rec?.availability === 'AVAILABLE' && ev && (
                  <svg
                    data-overlay="1"
                    viewBox={`0 0 ${rec.renderWidth} ${rec.renderHeight}`}
                    preserveAspectRatio="none"
                    style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', pointerEvents: 'none' }}
                  >
                    {ev.detections.map((d) => {
                      if (!d.bbox_px) return null;
                      const [x0, y0, x1, y1] = d.bbox_px;
                      const w = Math.max(4, x1 - x0);
                      const h = Math.max(4, y1 - y0);
                      return (
                        <g key={d.id}>
                          <rect data-det-id={d.id} x={x0} y={y0} width={w} height={h} fill="rgba(34,197,94,0.12)" stroke="#22c55e" strokeWidth={layout === 9 && focusedSlot === null ? 1.5 : 2} />
                          <text x={x0 + 2} y={Math.max(10, y0 - 2)} fill="#86efac" fontSize={layout === 9 && focusedSlot === null ? 9 : 11} fontFamily="monospace">
                            {d.type_id} {d.distance_m.toFixed(0)}m
                          </text>
                        </g>
                      );
                    })}
                  </svg>
                )}

                {(!rec || rec.availability !== 'AVAILABLE') && (
                  <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', background: 'rgba(15,23,42,0.88)', color: '#e2e8f0', fontSize: 11, textAlign: 'center', padding: 8 }}>
                    <strong>{rec?.availability ?? 'UNAVAILABLE'}</strong>
                    <span style={{ color: '#94a3b8' }}>{rec?.reason ?? 'Không có camera'}</span>
                  </div>
                )}
              </div>

              {/* Tile Footer Telemetry */}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '3px 6px', background: '#0f172a', color: '#cbd5e1', fontSize: 10 }}>
                <span>{rec?.effectiveFps?.toFixed(1) ?? '0.0'} FPS · {rec?.renderWidth ?? rw}×{rec?.renderHeight ?? rh}</span>
                <span>{ev?.counts.visible ?? 0} thấy · {ev?.counts.occluded ?? 0} khuất</span>
                <span>{rec?.freshnessS != null ? `trễ ${rec.freshnessS.toFixed(1)}s` : '—'} · {rec?.lastFrameSimMs != null ? `sim ${(rec.lastFrameSimMs / 1000).toFixed(1)}s` : '—'}</span>
                {onSelectForMap && dev && (
                  <button
                    type="button"
                    onClick={() => onSelectForMap(dev.device_id)}
                    style={{ fontSize: 9.5, background: 'transparent', color: '#60a5fa', border: 'none', cursor: 'pointer', padding: 0 }}
                  >
                    GIS
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {showCoverageMinimap && layout === 1 && focusedSlot === null && (() => {
        const s0 = streamsRef.current.get(0);
        const cov = s0?.evaluation?.coverage;
        const range = Math.max(20, s0?.pose?.far_m ?? 110);
        if (!cov || cov.nominal_polygon_enu.length < 3) return null;
        const toPt = (p: [number, number]) => `${(90 + (p[0] / range) * 75).toFixed(1)},${(90 - (p[1] / range) * 75).toFixed(1)}`;
        return (
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 10, paddingTop: 8, borderTop: '1px solid #e2e8f0', fontSize: 11.5, color: '#475569' }}>
            <svg width={180} height={180} viewBox="0 0 180 180" style={{ background: '#f8fafc', border: '1px solid #cbd5e1', borderRadius: 6 }} aria-label="Sơ đồ vùng phủ camera">
              <circle cx={90} cy={90} r={75} fill="none" stroke="#e2e8f0" strokeDasharray="3 3" />
              <polygon points={cov.nominal_polygon_enu.map(toPt).join(' ')} fill="rgba(59,130,246,0.16)" stroke="#2563eb" strokeWidth={1.2} />
              <polygon points={cov.visible_polygon_enu.map(toPt).join(' ')} fill="rgba(34,197,94,0.28)" stroke="#16a34a" strokeWidth={1.4} />
              <circle cx={90} cy={90} r={3.5} fill="#0f172a" />
            </svg>
            <div>
              <div><strong>Vùng phủ hình học:</strong> {cov.nominal_area_m2.toFixed(0)} m²</div>
              <div><strong>Vùng phủ khả kiến:</strong> {cov.visible_area_m2.toFixed(0)} m²</div>
              <div><strong>Tỷ lệ che khuất:</strong> {cov.occluded_fraction == null ? 'Không rõ' : `${(cov.occluded_fraction * 100).toFixed(1)}%`}</div>
              <div style={{ color: '#64748b', marginTop: 4 }}>Nguồn: <code>SIMULATED_CAMERA_PROJECTION</code></div>
            </div>
          </div>
        );
      })()}
    </div>
  );
}
