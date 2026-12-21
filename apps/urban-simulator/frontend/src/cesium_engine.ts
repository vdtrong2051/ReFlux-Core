/**
 * ReFlux S1 Urban Simulator — Refined Cesium 3D Engine (OC-06C.Fix01).
 *
 * Refinements over OC-06C:
 *   - Curated scenario-specific operational camera presets (no 16-33 km zoom-out default)
 *   - Higher road/terrain/building contrast without altering native geometry
 *   - True UAV runtime altitude (READY/IDLE/CHARGING stay grounded; drop-line/disc only airborne)
 *   - Distance-gated & selection-aware UAV labels (eliminates overlap)
 *   - Idle-aware FPS readout (reports `idleRender: true` instead of misleading 0 FPS)
 *   - Live camera heading & ground scale bar metrics derived from Cesium camera state
 *   - Stage-by-stage loading profiler (`manifestMs`, `initialTilesMs`, `firstUsableFrameMs`, `fullSceneReadyMs`)
 */

import { TileQueue, estimateTileBytes } from './tile_queue';
import type { SignalStateV2, UavStateV2, VehiclePoseV2 } from '../../../../shared/contracts/session_v1';
import { tProvenance, tStatus, tUavRole } from '../../../../shared/ui/i18n';
import type { CuratedPreset, LayerKey, OverlayDevice, SelectedEntity } from './types';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const C = (window as any).Cesium;

// F05: Improved visual contrast against light neutral terrain while preserving native geometry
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

const TILE_GROUPS: Record<string, LayerKey> = {
  roads: 'roads',
  junctions: 'roads',
  markings: 'markings',
  structures: 'structures',
  terrain: 'terrain',
  buildings: 'buildings',
  water: 'water',
  green: 'green',
  overview_roads: 'roads',
  overview_terrain: 'terrain',
};

const VEHICLE_ASSETS: Record<string, string> = {
  passenger: '/assets/car-kit/Models/GLB format/sedan.glb',
  car: '/assets/car-kit/Models/GLB format/sedan.glb',
  suv: '/assets/car-kit/Models/GLB format/suv.glb',
  motorcycle: '/assets/visual_v2/scooter.glb',
  bus: '/assets/visual_v2/bus.glb',
  truck: '/assets/visual_v2/truck.glb',
  ambulance: '/assets/infra/kenney/vehicles/ambulance.glb',
  police: '/assets/infra/kenney/vehicles/police.glb',
};

const VEHICLE_CONTRACT_KEYS: Record<string, string> = {
  passenger: 'VEHICLE_SEDAN',
  car: 'VEHICLE_SEDAN',
  suv: 'VEHICLE_SUV',
  motorcycle: 'VEHICLE_SCOOTER',
  bus: 'VEHICLE_BUS',
  truck: 'VEHICLE_TRUCK',
  ambulance: 'VEHICLE_AMBULANCE',
  police: 'VEHICLE_POLICE',
};

const UAV_CAMERA_OFFSET_M = -0.9;

const AIRBORNE_STATES = new Set(['TAKEOFF', 'TRANSIT', 'ON_MISSION', 'RETURNING', 'LANDING']);

export interface SceneCameraPreset {
  id: string;
  label: string;
  focus: [number, number, number];
  eye?: [number, number, number];
  heading: number;
  pitch: number;
  range: number;
  overview?: boolean;
}

export interface SceneManifest {
  map_key?: string;
  native_revision: string;
  network_sha256: string;
  revision: string;
  bounds?: [number, number, number, number];
  cameras: SceneCameraPreset[];
  tiles: Array<{
    path: string;
    layer: string;
    origin: [number, number, number];
    radius: number;
    triangles: number;
  }>;
}

export interface LoadTimings {
  manifestMs: number | null;
  initialTilesMs: number | null;
  firstUsableFrameMs: number | null;
  fullSceneReadyMs: number | null;
}

export interface EngineMetrics {
  ready: boolean;
  loadingStage: string;
  revision: string | null;
  loadedTiles: number;
  wantedTiles: number;
  pendingTiles: number;
  fps: number;
  idleRender: boolean;
  frames: number;
  headingDeg: number;
  metersPerPixel: number;
  vehicles: number;
  signals: number;
  uavs: number;
  devices: number;
  cameras: SceneCameraPreset[];
  followingId: string | null;
  loadTimings: LoadTimings;
  error: string | null;
}

function deviceLayer(type: string): LayerKey | null {
  const t = type.toUpperCase();
  if (t.includes('FIXED_CAMERA')) return 'cameras';
  if (t.includes('TRAFFIC_SENSOR') || t.includes('SENSOR')) return 'sensors';
  if (t.includes('GUARD_STATION') || t.includes('UAV_DOCK') || t === 'IOC') return 'stations';
  if (t.includes('VARIABLE_MESSAGE_SIGN') || t.includes('DIRECTIONAL_BOARD') || t.includes('VMS')) return 'vms';
  if (t.includes('COMMUNICATION_NODE')) return 'comms';
  if (t.includes('TEMPORARY_TRAFFIC_SIGNAL')) return 'signals';
  if (t.includes('UAV')) return null;
  if (t.includes('FIXED_TRAFFIC_SIGNAL')) return null;
  return 'comms';
}

function deviceProxyStyle(type: string): { color: string; size: number; useModel?: string; placeholder: boolean } {
  const t = type.toUpperCase();
  if (t.includes('FIXED_CAMERA')) return { color: '#0f766e', size: 10, useModel: '/assets/visual_v2/cctv.glb', placeholder: false };
  if (t.includes('TEMPORARY_TRAFFIC_SIGNAL')) return { color: '#d97706', size: 11, placeholder: true };
  if (t.includes('TRAFFIC_SENSOR')) return { color: '#0284c7', size: 8, placeholder: true };
  if (t === 'IOC') return { color: '#142642', size: 14, placeholder: true };
  if (t.includes('GUARD_STATION')) return { color: '#1e3a8a', size: 12, placeholder: true };
  if (t.includes('UAV_DOCK')) return { color: '#0d9488', size: 10, placeholder: true };
  if (t.includes('VARIABLE_MESSAGE_SIGN')) return { color: '#2563eb', size: 11, placeholder: true };
  if (t.includes('DIRECTIONAL_BOARD')) return { color: '#f59e0b', size: 10, placeholder: true };
  return { color: '#64748b', size: 9, placeholder: true };
}

function contractScale(contract: any, fallback = 1): number {
  const s = Number(contract?.transform_metadata?.scale_xyz?.[0]);
  return Number.isFinite(s) && s > 0 ? s : fallback;
}

function contractOrientation(pos: any, contract: any, C: any, headingDeg = 0): any {
  const rot = contract?.transform_metadata?.rotation_offset_deg ?? [0, 0, 0];
  const h = C.Math.toRadians(headingDeg + Number(rot[0] ?? 0));
  const p = C.Math.toRadians(Number(rot[1] ?? 0));
  const r = C.Math.toRadians(Number(rot[2] ?? 0));
  return C.Transforms.headingPitchRollQuaternion(pos, new C.HeadingPitchRoll(h, p, r));
}

function offsetPositionEnu(origin: any, east: number, north: number, up: number, C: any): any {
  const enu = C.Transforms.eastNorthUpToFixedFrame(origin);
  return C.Matrix4.multiplyByPoint(enu, new C.Cartesian3(east, north, up), new C.Cartesian3());
}

/** Build recognizable multi-part procedural Cesium entity specs around ground/parent origin. */
function buildProceduralParts(type: string, origin: any, C: any): Array<{ suffix: string; spec: any }> {
  const t = type.toUpperCase();
  const at = (e: number, n: number, u: number) => offsetPositionEnu(origin, e, n, u, C);
  const css = (hex: string, alpha = 1) => C.Color.fromCssColorString(hex).withAlpha(alpha);
  const parts: Array<{ suffix: string; spec: any }> = [];

  if (t.includes('GUARD_STATION')) {
    parts.push({ suffix: '', spec: { position: at(0, 0, 1.8), box: { dimensions: new C.Cartesian3(5.0, 4.0, 3.2), material: css('#1e3a8a'), outline: true, outlineColor: C.Color.WHITE }, label: { text: 'Trạm gác', font: '600 11px Segoe UI', fillColor: C.Color.WHITE, showBackground: true, pixelOffset: new C.Cartesian2(0, -28), distanceDisplayCondition: new C.DistanceDisplayCondition(0, 1200) } } });
    parts.push({ suffix: 'roof', spec: { position: at(0, 0, 3.65), box: { dimensions: new C.Cartesian3(6.2, 5.2, 0.45), material: css('#0f172a'), outline: true, outlineColor: css('#60a5fa') } } });
    parts.push({ suffix: 'door', spec: { position: at(0, -2.05, 1.15), box: { dimensions: new C.Cartesian3(1.2, 0.2, 2.2), material: css('#f8fafc') } } });
    for (const [idx, [px, py]] of [[-2.6, -2.1], [2.6, -2.1], [-2.6, 2.1], [2.6, 2.1]].entries()) {
      parts.push({ suffix: `pillar-${idx}`, spec: { position: at(px, py, 1.75), cylinder: { length: 3.5, topRadius: 0.16, bottomRadius: 0.18, material: css('#cbd5e1') } } });
    }
    parts.push({ suffix: 'antenna', spec: { position: at(1.8, 1.4, 5.1), cylinder: { length: 2.6, topRadius: 0.05, bottomRadius: 0.1, material: css('#38bdf8') } } });
    return parts;
  }
  if (t.includes('UAV_DOCK')) {
    parts.push({ suffix: '', spec: { position: at(0, 0, 0.35), cylinder: { length: 0.7, topRadius: 4.5, bottomRadius: 4.8, material: css('#0d9488'), outline: true, outlineColor: C.Color.WHITE } } });
    parts.push({ suffix: 'ring', spec: { position: at(0, 0, 0.72), ellipse: { semiMajorAxis: 3.4, semiMinorAxis: 3.4, material: css('#0f172a', 0.45), outline: true, outlineColor: css('#facc15') } } });
    for (const [idx, [px, py]] of [[-4.2, 0], [4.2, 0], [0, -4.2], [0, 4.2]].entries()) {
      parts.push({ suffix: `pylon-${idx}`, spec: { position: at(px, py, 1.0), cylinder: { length: 1.5, topRadius: 0.18, bottomRadius: 0.22, material: css('#334155') } } });
    }
    parts.push({ suffix: 'beacon', spec: { position: at(4.2, 0, 1.9), ellipsoid: { radii: new C.Cartesian3(0.25, 0.25, 0.25), material: css('#22c55e') } } });
    return parts;
  }
  if (t.includes('UAV_CAMERA')) {
    parts.push({ suffix: '', spec: { position: at(0, 0, 0), ellipsoid: { radii: new C.Cartesian3(0.45, 0.45, 0.38), material: css('#111827'), outline: true, outlineColor: css('#60a5fa') } } });
    parts.push({ suffix: 'lens', spec: { position: at(0, 0.38, -0.1), cylinder: { length: 0.35, topRadius: 0.2, bottomRadius: 0.22, material: css('#38bdf8') } } });
    return parts;
  }
  if (t.includes('TRAFFIC_SENSOR')) {
    parts.push({ suffix: '', spec: { position: at(0, 0, 2.2), cylinder: { length: 4.4, topRadius: 0.12, bottomRadius: 0.18, material: css('#475569') } } });
    parts.push({ suffix: 'box', spec: { position: at(0, 0.35, 3.6), box: { dimensions: new C.Cartesian3(0.9, 0.65, 1.0), material: css('#0284c7'), outline: true, outlineColor: C.Color.WHITE } } });
    parts.push({ suffix: 'radar', spec: { position: at(0, 0.72, 3.85), box: { dimensions: new C.Cartesian3(0.75, 0.2, 0.55), material: css('#e0f2fe'), outline: true, outlineColor: css('#0369a1') } } });
    return parts;
  }
  if (t.includes('COMMUNICATION_NODE')) {
    parts.push({ suffix: '', spec: { position: at(0, 0, 1.3), box: { dimensions: new C.Cartesian3(1.8, 1.4, 2.6), material: css('#334155'), outline: true, outlineColor: css('#22d3ee') } } });
    parts.push({ suffix: 'mast', spec: { position: at(0.4, 0, 4.1), cylinder: { length: 3.4, topRadius: 0.08, bottomRadius: 0.14, material: css('#94a3b8') } } });
    parts.push({ suffix: 'status-ok', spec: { position: at(0.4, 0, 5.9), ellipsoid: { radii: new C.Cartesian3(0.2, 0.2, 0.2), material: css('#22c55e') } } });
    parts.push({ suffix: 'status-link', spec: { position: at(-0.4, -0.75, 2.1), ellipsoid: { radii: new C.Cartesian3(0.14, 0.14, 0.14), material: css('#38bdf8') } } });
    return parts;
  }
  if (t === 'IOC') {
    parts.push({ suffix: '', spec: { position: at(0, 0, 3.5), box: { dimensions: new C.Cartesian3(10, 8, 7), material: css('#142642'), outline: true, outlineColor: css('#60a5fa') } } });
    parts.push({ suffix: 'penthouse', spec: { position: at(0, 0, 7.6), box: { dimensions: new C.Cartesian3(6.2, 4.8, 1.4), material: css('#1e3a8a'), outline: true, outlineColor: C.Color.WHITE } } });
    for (const [idx, px] of [-2.2, 0, 2.2].entries()) {
      parts.push({ suffix: `array-${idx}`, spec: { position: at(px, 1.2, 9.6), cylinder: { length: 2.8, topRadius: 0.08, bottomRadius: 0.16, material: css('#38bdf8') } } });
    }
    return parts;
  }
  if (t.includes('TEMPORARY_TRAFFIC_SIGNAL')) {
    parts.push({ suffix: '', spec: { position: at(0, 0, 1.7), cylinder: { length: 3.4, topRadius: 0.1, bottomRadius: 0.15, material: css('#f59e0b') } } });
    parts.push({ suffix: 'head', spec: { position: at(0, 0, 3.3), box: { dimensions: new C.Cartesian3(0.65, 0.5, 1.4), material: css('#1f2937'), outline: true, outlineColor: css('#f59e0b') } } });
    parts.push({ suffix: 'tripod-base', spec: { position: at(0, 0, 0.2), cylinder: { length: 0.4, topRadius: 0.25, bottomRadius: 0.9, material: css('#d97706') } } });
    return parts;
  }
  if (t.includes('DIRECTIONAL_BOARD')) {
    parts.push({ suffix: '', spec: { position: at(0, 0, 4.0), box: { dimensions: new C.Cartesian3(5.6, 0.35, 1.8), material: css('#1d4ed8'), outline: true, outlineColor: C.Color.WHITE } } });
    for (const [idx, px] of [-2.0, 2.0].entries()) {
      parts.push({ suffix: `post-${idx}`, spec: { position: at(px, 0, 1.7), cylinder: { length: 3.4, topRadius: 0.12, bottomRadius: 0.16, material: css('#64748b') } } });
    }
    return parts;
  }
  return [{ suffix: '', spec: { position: at(0, 0, 1.5), box: { dimensions: new C.Cartesian3(3, 3, 3), material: css('#475569'), outline: true, outlineColor: C.Color.WHITE } } }];
}

export class UrbanCesiumEngine {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private viewer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private primitives: any;
  private tileQueue = new TileQueue({ limit: 6, maxBytes: 40 * 1024 * 1024 });
  private manifest: SceneManifest | null = null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private loadedTiles = new Map<string, { p: any; layer: string }>();
  private wantedTiles = new Set<string>();
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private vegetation = new Map<string, any>();
  private vegetationRows: Array<{ id: string; position: [number, number, number]; model: string }> = [];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private signals: Array<{ entity: any; h: { id: string; tls: string; link_index: number; position: [number, number, number] } }> = [];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private signalByTls = new Map<string, Array<{ entity: any; h: { id: string; tls: string; link_index: number; position: [number, number, number] } }>>();
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private vehicles = new Map<string, any>();
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private vehMotion = new Map<string, { start: any; end: any; at: number }>();
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private uavs = new Map<string, { entity: any; camera: any; cameraLens: any; drop: any; disc: any; trail: any; trailPos: any[]; state: string }>();
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private devices = new Map<string, { entity: any; entities: any[]; layer: LayerKey; meta: OverlayDevice }>();
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private eventMarkers = new Map<string, any>();
  private assetContracts = new Map<string, any>();
  private assetContractsByCategory = new Map<string, any>();
  private assetContractsReady: Promise<void>;
  private pendingOverlayDevices: OverlayDevice[] | null = null;
  private layers: Record<LayerKey, boolean>;
  private serial = 0;
  private pending = 0;
  private locked = false;
  private mode: 'overview' | 'detail' = 'detail';
  private focus: [number, number, number] | null = null;
  private ready = false;
  private loadingStage = 'Sẵn sàng';
  private error: string | null = null;
  private frames = 0;
  private fps = 0;
  private idleRender = true;
  private headingDeg = 0;
  private metersPerPixel = 1;
  private lastFpsAt = performance.now();
  private rafId = 0;
  private fpsTimer = 0;
  private moveTimer = 0;
  private followId: string | null = null;
  private selectedId: string | null = null;
  private loadTimings: LoadTimings = {
    manifestMs: null,
    initialTilesMs: null,
    firstUsableFrameMs: null,
    fullSceneReadyMs: null,
  };
  private onSelect: (sel: SelectedEntity | null) => void;
  private onMetrics: (m: EngineMetrics) => void;

  constructor(
    container: HTMLElement,
    initialLayers: Record<LayerKey, boolean>,
    onSelect: (sel: SelectedEntity | null) => void,
    onMetrics: (m: EngineMetrics) => void,
  ) {
    if (!C) throw new Error('CESIUM_NOT_LOADED');
    this.layers = { ...initialLayers };
    this.onSelect = onSelect;
    this.onMetrics = onMetrics;
    this.assetContractsReady = this.loadAssetContracts();

    this.viewer = new C.Viewer(container, {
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

    const scene = this.viewer.scene;
    scene.globe.show = false;
    scene.fog.enabled = false;
    if (scene.skyBox) scene.skyBox.show = false;
    if (scene.skyAtmosphere) scene.skyAtmosphere.show = false;
    if (scene.sun) scene.sun.show = false;
    if (scene.moon) scene.moon.show = false;
    scene.backgroundColor = C.Color.fromCssColorString('#d4e0ea');
    this.viewer.clock.currentTime = C.JulianDate.fromIso8601('2026-12-13T05:00:00Z');
    this.viewer.clock.shouldAnimate = false;

    const cc = scene.screenSpaceCameraController;
    cc.minimumZoomDistance = 1.5;
    cc.maximumZoomDistance = 35000;
    cc.enableRotate = true;
    cc.enableTranslate = true;
    cc.enableZoom = true;
    cc.enableTilt = true;

    this.primitives = scene.primitives.add(new C.PrimitiveCollection());

    scene.renderError.addEventListener((_s: unknown, err: unknown) => {
      this.error = `Lỗi đồ họa 3D: ${String(err)}`;
      this.emitMetrics();
    });
    scene.canvas.addEventListener('webglcontextlost', () => {
      this.error = 'Mất ngữ cảnh đồ họa WebGL.';
      this.emitMetrics();
    });
    scene.postRender.addEventListener(() => {
      this.frames += 1;
      this.updateCameraScale();
    });

    // Entity picking
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    this.viewer.screenSpaceEventHandler.setInputAction((ev: any) => {
      const picked = scene.pick(ev.position);
      const ent = picked?.id;
      const meta = ent?.properties?.refluxMeta?.getValue?.() as SelectedEntity | undefined;
      this.selectedId = meta?.id ?? null;
      this.refreshUavLabelVisibility();
      this.onSelect(meta ?? null);
    }, C.ScreenSpaceEventType.LEFT_CLICK);

    // Camera move -> refresh local LOD tiles
    this.viewer.camera.moveEnd.addEventListener(() => {
      this.updateCameraScale();
      if (this.locked || !this.manifest || this.viewer.isDestroyed()) return;
      window.clearTimeout(this.moveTimer);
      this.moveTimer = window.setTimeout(() => {
        if (!this.manifest || this.viewer.isDestroyed()) return;
        const p = this.viewer.camera.positionCartographic;
        const center: [number, number, number] = [C.Math.toDegrees(p.longitude), C.Math.toDegrees(p.latitude), 0];
        const h = Math.max(80, p.height);
        void this.refreshTiles(center, Math.max(220, h * 1.6), h > 2100);
      }, 120);
    });

    // Smooth 100ms interpolation loop for live vehicles
    const animate = () => {
      if (this.viewer.isDestroyed()) return;
      const now = performance.now();
      let dirty = false;
      for (const [id, m] of this.vehMotion) {
        const e = this.vehicles.get(id);
        if (!e) {
          this.vehMotion.delete(id);
          continue;
        }
        const t = Math.min(1, Math.max(0, (now - m.at) / 140));
        e.position = C.Cartesian3.lerp(m.start, m.end, t, new C.Cartesian3());
        dirty = true;
        if (t >= 1) this.vehMotion.delete(id);
      }
      if (dirty) scene.requestRender();
      this.rafId = window.requestAnimationFrame(animate);
    };
    this.rafId = window.requestAnimationFrame(animate);

    this.fpsTimer = window.setInterval(() => {
      const now = performance.now();
      const dt = now - this.lastFpsAt;
      if (dt >= 900) {
        if (this.frames > 0) {
          this.fps = Math.round((this.frames * 1000) / dt);
          this.idleRender = false;
        } else {
          this.idleRender = true;
        }
        this.frames = 0;
        this.lastFpsAt = now;
        this.emitMetrics();
      }
    }, 950);
  }

  private async loadAssetContracts(): Promise<void> {
    try {
      const response = await fetch('/api/v1/assets', { credentials: 'same-origin' });
      if (!response.ok) throw new Error(`ASSET_CONTRACT_HTTP_${response.status}`);
      const payload = await response.json();
      this.assetContracts.clear();
      this.assetContractsByCategory.clear();
      for (const row of payload.assets ?? []) {
        const regKey = String(row.registry_key ?? row.device_type ?? '').toUpperCase();
        const catKey = String(row.category ?? '').toUpperCase();
        if (regKey) this.assetContracts.set(regKey, row);
        if (catKey && !this.assetContractsByCategory.has(catKey)) {
          this.assetContractsByCategory.set(catKey, row);
        }
      }
      if (!this.viewer?.isDestroyed?.() && this.pendingOverlayDevices) {
        const queued = this.pendingOverlayDevices;
        this.pendingOverlayDevices = null;
        this.setOverlayDevices(queued);
      }
    } catch (error) {
      this.error = `Không tải được hợp đồng tài nguyên: ${String(error)}`;
      this.emitMetrics();
    }
  }

  getAssetContractsReady(): Promise<void> {
    return this.assetContractsReady;
  }

  resolveAssetContract(type: string): any | null {
    const key = String(type || '').toUpperCase();
    return this.assetContracts.get(key) ?? this.assetContractsByCategory.get(key) ?? null;
  }

  private updateCameraScale(): void {
    if (this.viewer.isDestroyed()) return;
    const cam = this.viewer.camera;
    this.headingDeg = (C.Math.toDegrees(cam.heading) + 360) % 360;
    const canvas = this.viewer.scene.canvas;
    const h = Math.max(10, cam.positionCartographic?.height ?? 300);
    const fovy = cam.frustum?.fovy ?? C.Math.toRadians(60);
    const viewH = Math.max(1, canvas.clientHeight || canvas.height || 700);
    this.metersPerPixel = (2 * h * Math.tan(fovy / 2)) / viewH;
  }

  private cart(p: [number, number, number] | number[]) {
    return C.Cartesian3.fromDegrees(p[0], p[1], p[2] || 0);
  }

  setSelectedId(id: string | null): void {
    this.selectedId = id;
    this.refreshUavLabelVisibility();
    if (!this.viewer.isDestroyed()) this.viewer.scene.requestRender();
  }

  private refreshUavLabelVisibility(): void {
    for (const [uid, rec] of this.uavs) {
      const showLbl = this.selectedId === uid || AIRBORNE_STATES.has(rec.state);
      if (rec.entity.label) {
        rec.entity.label.show = showLbl;
      }
    }
  }

  private emitMetrics(): void {
    this.onMetrics(this.getMetrics());
  }

  getMetrics(): EngineMetrics {
    return {
      ready: this.ready,
      loadingStage: this.loadingStage,
      revision: this.manifest?.native_revision ?? null,
      loadedTiles: this.loadedTiles.size,
      wantedTiles: this.wantedTiles.size,
      pendingTiles: this.pending,
      fps: this.fps,
      idleRender: this.idleRender,
      frames: this.frames,
      headingDeg: Math.round(this.headingDeg),
      metersPerPixel: this.metersPerPixel,
      vehicles: this.vehicles.size,
      signals: this.signals.length,
      uavs: this.uavs.size,
      devices: this.devices.size,
      cameras: this.manifest?.cameras ?? [],
      followingId: this.followId,
      loadTimings: { ...this.loadTimings },
      error: this.error,
    };
  }

  clearScene(): void {
    this.serial += 1;
    this.tileQueue.begin();
    this.ready = false;
    this.loadingStage = 'Đang dọn dẹp dữ liệu bản đồ cũ';
    this.error = null;
    this.manifest = null;
    this.pending = 0;
    this.followId = null;
    this.selectedId = null;
    this.loadTimings = {
      manifestMs: null,
      initialTilesMs: null,
      firstUsableFrameMs: null,
      fullSceneReadyMs: null,
    };
    if (!this.viewer.isDestroyed()) {
      this.viewer.trackedEntity = undefined;
      this.primitives.removeAll();
      this.viewer.entities.removeAll();
    }
    this.loadedTiles.clear();
    this.wantedTiles.clear();
    this.vegetation.clear();
    this.vegetationRows = [];
    this.signals = [];
    this.signalByTls.clear();
    this.vehicles.clear();
    this.vehMotion.clear();
    this.uavs.clear();
    this.devices.clear();
    this.eventMarkers.clear();
    this.emitMetrics();
  }

  async loadActiveScene(cacheBust?: string, defaultPreset?: CuratedPreset | null): Promise<void> {
    this.clearScene();
    const mySerial = this.serial;
    const t0 = performance.now();
    this.loadingStage = 'Đang tải dữ liệu bản đồ';
    this.emitMetrics();
    const qs = cacheBust ? `?t=${encodeURIComponent(cacheBust)}` : '';
    try {
      const r = await fetch(`/scene/scene.json${qs}`, { credentials: 'same-origin' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const manifest = (await r.json()) as SceneManifest;
      if (mySerial !== this.serial || this.viewer.isDestroyed()) return;
      this.manifest = manifest;
      this.loadTimings.manifestMs = Math.round(performance.now() - t0);
      this.loadingStage = 'Đang hiển thị khu vực chính';
      this.emitMetrics();

      const tTile = performance.now();
      if (defaultPreset) {
        await this.applyPresetObject(defaultPreset);
      } else {
        // Fallback: prefer first non-overview camera so default view is operational, not 16 km away
        const opCam = manifest.cameras.find((c) => !c.overview) ?? manifest.cameras[0];
        if (opCam) await this.applyCameraPreset(opCam.id);
      }
      if (mySerial !== this.serial) return;
      this.loadTimings.initialTilesMs = Math.round(performance.now() - tTile);
      this.loadTimings.firstUsableFrameMs = Math.round(performance.now() - t0);
      this.loadTimings.fullSceneReadyMs = Math.round(performance.now() - t0);
      this.loadingStage = 'Sẵn sàng';
      this.emitMetrics();
    } catch (err) {
      if (mySerial === this.serial) {
        this.error = `Không tải được dữ liệu bản đồ: ${String(err)}`;
        this.loadingStage = 'Lỗi tải dữ liệu';
        this.emitMetrics();
      }
    }
  }

  private async ensureDetailMetadata(mySerial: number): Promise<void> {
    if (!this.manifest || this.signals.length > 0 || this.vegetationRows.length > 0) return;
    const rev = encodeURIComponent(this.manifest.native_revision);
    try {
      const [vegRes, headRes] = await Promise.all([
        fetch(`/scene/environment/vegetation.json?r=${rev}`, { credentials: 'same-origin' }),
        fetch(`/scene/roads/signal_heads.json?r=${rev}`, { credentials: 'same-origin' }),
      ]);
      if (mySerial !== this.serial || this.viewer.isDestroyed()) return;
      if (vegRes.ok) {
        this.vegetationRows = await vegRes.json();
      }
      if (headRes.ok) {
        const heads = (await headRes.json()) as Array<{
          id: string;
          tls: string;
          link_index: number;
          position: [number, number, number];
        }>;
        for (const h of heads) {
          const meta: SelectedEntity = {
            category: 'Đầu đèn tín hiệu',
            id: h.id,
            label: `Đầu đèn ${h.id}`,
            followable: false,
            geo: h.position,
            fields: [
              { key: 'Bộ điều khiển', value: h.tls },
              { key: 'Chỉ số làn tín hiệu', value: String(h.link_index) },
              { key: 'Nguồn gốc', value: tProvenance('MAP_NATIVE_BOUND') },
              { key: 'Tọa độ', value: `${h.position[0].toFixed(5)}, ${h.position[1].toFixed(5)}` },
            ],
          };
          const entity = this.viewer.entities.add({
            id: `signal-${h.id}`,
            position: this.cart(h.position),
            point: {
              pixelSize: 7,
              color: C.Color.DARKSLATEGRAY,
              outlineColor: C.Color.WHITE,
              outlineWidth: 1.5,
            },
            properties: { refluxMeta: meta },
            show: false,
          });
          const rec = { entity, h };
          this.signals.push(rec);
          const list = this.signalByTls.get(h.tls) ?? [];
          list.push(rec);
          this.signalByTls.set(h.tls, list);
        }
      }
    } catch {
      // Optional detail metadata; never block core map rendering.
    }
  }

  private async refreshTiles(focus: [number, number, number], range: number, overview: boolean): Promise<void> {
    if (!this.manifest || this.viewer.isDestroyed()) return;
    const mySerial = ++this.serial;
    const epoch = this.tileQueue.begin();
    this.pending = 1;
    const center = this.cart(focus);
    const pool = this.manifest.tiles.filter((t) =>
      overview ? t.layer.startsWith('overview_') : !t.layer.startsWith('overview_'),
    );
    const radius = Math.max(350, Math.min(1500, range * 1.45));
    const wanted = overview
      ? pool
      : pool.filter((t) => C.Cartesian3.distance(new C.Cartesian3(...t.origin), center) - t.radius <= radius);
    this.wantedTiles = new Set(wanted.map((t) => t.path));
    this.emitMetrics();

    try {
      for (const [path, row] of this.loadedTiles) {
        if (!this.wantedTiles.has(path)) {
          this.primitives.remove(row.p);
          this.loadedTiles.delete(path);
        }
      }
      const dist = (t: SceneManifest['tiles'][0]) =>
        C.Cartesian3.distance(new C.Cartesian3(...t.origin), center) - t.radius;
      const missing = wanted.filter((t) => !this.loadedTiles.has(t.path)).sort((a, b) => dist(a) - dist(b));
      const rev = encodeURIComponent(this.manifest.native_revision);

      await Promise.all(
        missing.map((t) =>
          this.tileQueue.schedule(epoch, estimateTileBytes(t), async (signal) => {
            const resp = await fetch(`/scene/${t.path}?r=${rev}`, { signal, credentials: 'same-origin' });
            if (!resp.ok || mySerial !== this.serial || this.viewer.isDestroyed()) return null;
            const buf = await resp.arrayBuffer();
            if (mySerial !== this.serial || this.viewer.isDestroyed()) return null;
            const dv = new DataView(buf);
            const n = dv.getUint32(0, true);
            const idxCount = dv.getUint32(4, true);
            if (!n || idxCount % 3 || buf.byteLength !== 8 + n * 12 + idxCount * 4) return null;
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
            const grp = TILE_GROUPS[t.layer] ?? 'roads';
            const p = new C.Primitive({
              geometryInstances: new C.GeometryInstance({
                geometry: geom,
                attributes: {
                  color: C.ColorGeometryInstanceAttribute.fromColor(
                    C.Color.fromCssColorString(TILE_COLORS[t.layer] ?? '#94a3b8'),
                  ),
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
              show: this.layers[grp] !== false,
            });
            this.primitives.add(p);
            this.loadedTiles.set(t.path, { p, layer: t.layer });
            this.viewer.scene.requestRender();
            return true;
          }),
        ),
      );
      if (mySerial !== this.serial || this.viewer.isDestroyed()) return;

      if (!overview) {
        this.loadingStage = 'Đang tải hạ tầng';
        await this.ensureDetailMetadata(mySerial);
        if (mySerial !== this.serial || this.viewer.isDestroyed()) return;
      }

      const maxVeg = overview ? 0 : Math.max(100, Math.min(550, range));
      const nearby = this.vegetationRows
        .filter((x) => C.Cartesian3.distance(this.cart(x.position), center) < maxVeg)
        .slice(0, 120);
      const vegIds = new Set(nearby.map((x) => x.id));
      for (const [id, ent] of this.vegetation) {
        if (!vegIds.has(id)) {
          this.viewer.entities.remove(ent);
          this.vegetation.delete(id);
        }
      }
      for (const row of nearby) {
        if (!this.vegetation.has(row.id)) {
          const e = this.viewer.entities.add({
            id: `veg-${row.id}`,
            position: this.cart(row.position),
            model: { uri: `/assets/${row.model}`, scale: 1, minimumPixelSize: 0 },
            show: this.layers.green,
          });
          this.vegetation.set(row.id, e);
        }
      }

      for (const rec of this.signals) {
        const d = C.Cartesian3.distance(rec.entity.position.getValue(this.viewer.clock.currentTime), center);
        rec.entity.show = this.layers.signals && !overview && d < Math.max(500, range * 1.6);
      }

      this.ready = true;
      this.loadingStage = 'Sẵn sàng';
      this.error = null;
      this.viewer.scene.requestRender();
    } catch (err) {
      if (mySerial === this.serial) {
        this.error = String(err);
      }
    } finally {
      if (mySerial === this.serial) {
        this.pending = 0;
        this.emitMetrics();
      }
    }
  }

  async applyPresetObject(preset: CuratedPreset): Promise<void> {
    if (!this.manifest || this.viewer.isDestroyed()) return;
    this.stopFollow();
    this.locked = true;
    this.mode = preset.overview ? 'overview' : 'detail';
    this.focus = preset.focus;
    try {
      if (preset.eye && preset.overview) {
        this.viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
        this.viewer.camera.setView({
          destination: this.cart(preset.eye),
          orientation: {
            heading: C.Math.toRadians(preset.heading),
            pitch: C.Math.toRadians(preset.pitch),
            roll: 0,
          },
        });
      } else {
        this.viewer.camera.lookAt(
          this.cart(preset.focus),
          new C.HeadingPitchRange(C.Math.toRadians(preset.heading), C.Math.toRadians(preset.pitch), preset.range),
        );
        this.viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
      }
      this.updateCameraScale();
      await this.refreshTiles(preset.focus, preset.range, preset.overview);
      this.viewer.scene.requestRender();
    } finally {
      this.locked = false;
    }
  }

  async applyCameraPreset(id: string): Promise<void> {
    if (!this.manifest || this.viewer.isDestroyed()) return;
    const preset = this.manifest.cameras.find((c) => c.id === id) ?? this.manifest.cameras[0];
    if (!preset) return;
    this.stopFollow();
    this.locked = true;
    this.mode = preset.overview ? 'overview' : 'detail';
    this.focus = preset.focus;
    try {
      if (preset.eye) {
        this.viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
        this.viewer.camera.setView({
          destination: this.cart(preset.eye),
          orientation: {
            heading: C.Math.toRadians(preset.heading),
            pitch: C.Math.toRadians(preset.pitch),
            roll: 0,
          },
        });
      } else {
        this.viewer.camera.lookAt(
          this.cart(preset.focus),
          new C.HeadingPitchRange(C.Math.toRadians(preset.heading), C.Math.toRadians(preset.pitch), preset.range),
        );
        this.viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
      }
      this.updateCameraScale();
      await this.refreshTiles(preset.focus, preset.range, Boolean(preset.overview));
      this.viewer.scene.requestRender();
    } finally {
      this.locked = false;
    }
  }

  async setTopDown(): Promise<void> {
    if (!this.manifest || this.viewer.isDestroyed()) return;
    const target = this.focus ?? this.manifest.cameras[0]?.focus;
    if (!target) return;
    this.stopFollow();
    this.locked = true;
    this.mode = 'detail';
    try {
      this.viewer.camera.lookAt(this.cart(target), new C.HeadingPitchRange(0, C.Math.toRadians(-88), 520));
      this.viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
      this.updateCameraScale();
      await this.refreshTiles(target, 520, false);
      this.viewer.scene.requestRender();
    } finally {
      this.locked = false;
    }
  }

  async setPerspective(): Promise<void> {
    if (!this.manifest || this.viewer.isDestroyed()) return;
    const target = this.focus ?? this.manifest.cameras[0]?.focus;
    if (!target) return;
    this.stopFollow();
    this.locked = true;
    this.mode = 'detail';
    try {
      this.viewer.camera.lookAt(this.cart(target), new C.HeadingPitchRange(C.Math.toRadians(35), C.Math.toRadians(-34), 300));
      this.viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
      this.updateCameraScale();
      await this.refreshTiles(target, 300, false);
      this.viewer.scene.requestRender();
    } finally {
      this.locked = false;
    }
  }

  zoomBy(direction: 'in' | 'out'): void {
    if (this.viewer.isDestroyed()) return;
    const h = Math.max(30, this.viewer.camera.positionCartographic?.height ?? 200);
    const step = Math.max(25, h * 0.35);
    if (direction === 'in') this.viewer.camera.zoomIn(step);
    else this.viewer.camera.zoomOut(step);
    this.updateCameraScale();
    this.viewer.scene.requestRender();
  }

  async focusGeo(geo: [number, number, number], range = 140): Promise<void> {
    if (this.viewer.isDestroyed()) return;
    this.stopFollow();
    this.locked = true;
    this.mode = 'detail';
    this.focus = geo;
    try {
      this.viewer.camera.lookAt(this.cart(geo), new C.HeadingPitchRange(C.Math.toRadians(35), C.Math.toRadians(-34), range));
      this.viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
      this.updateCameraScale();
      await this.refreshTiles(geo, range, false);
      this.viewer.scene.requestRender();
    } finally {
      this.locked = false;
    }
  }

  followEntity(id: string): boolean {
    const ent = this.vehicles.get(id) ?? this.uavs.get(id)?.entity;
    if (!ent || this.viewer.isDestroyed()) return false;
    this.followId = id;
    this.selectedId = id;
    this.refreshUavLabelVisibility();
    this.viewer.trackedEntity = ent;
    this.viewer.scene.requestRender();
    this.emitMetrics();
    return true;
  }

  stopFollow(): void {
    if (!this.followId) return;
    this.followId = null;
    if (!this.viewer.isDestroyed()) {
      this.viewer.trackedEntity = undefined;
    }
    this.emitMetrics();
  }

  setLayer(key: LayerKey, on: boolean): void {
    this.layers[key] = on;
    for (const row of this.loadedTiles.values()) {
      if ((TILE_GROUPS[row.layer] ?? 'roads') === key) {
        row.p.show = on;
      }
    }
    if (key === 'green') {
      for (const e of this.vegetation.values()) e.show = on;
    } else if (key === 'vehicles') {
      for (const e of this.vehicles.values()) e.show = on;
    } else if (key === 'signals') {
      for (const rec of this.signals) rec.entity.show = on && this.mode === 'detail';
      for (const row of this.devices.values()) {
        if (row.layer === 'signals') {
          for (const ent of row.entities) ent.show = on;
        }
      }
    } else if (key === 'uavs') {
      for (const u of this.uavs.values()) {
        const airborne = AIRBORNE_STATES.has(u.state);
        u.entity.show = on;
        u.camera.show = on;
        u.cameraLens.show = on;
        u.drop.show = on && airborne;
        u.disc.show = on && airborne;
        u.trail.show = on && airborne;
      }
    } else {
      for (const row of this.devices.values()) {
        if (row.layer === key) {
          for (const ent of row.entities) ent.show = on;
        }
      }
    }
    if (!this.viewer.isDestroyed()) this.viewer.scene.requestRender();
  }

  updateLiveState(
    vehicles: Map<string, VehiclePoseV2>,
    signals: Map<string, SignalStateV2>,
    uavs: Map<string, UavStateV2>,
  ): void {
    if (this.viewer.isDestroyed()) return;
    const now = performance.now();
    const seenVeh = new Set<string>();
    for (const [id, v] of vehicles) {
      if (!v.position || v.position.length < 2) continue;
      seenVeh.add(id);
      const endPos = this.cart(v.position);
      const orientation = C.Transforms.headingPitchRollQuaternion(
        endPos,
        new C.HeadingPitchRoll(C.Math.toRadians((v.heading_deg ?? 0) - 90), 0, 0),
      );
      const vClass = v.type_id === 'car' ? 'passenger' : v.type_id;
      const isSuv = vClass === 'passenger' && /[048]$/.test(id);
      const vehKey = isSuv ? 'VEHICLE_SUV' : (VEHICLE_CONTRACT_KEYS[vClass] ?? 'VEHICLE_SEDAN');
      const vehContract = this.resolveAssetContract(vehKey);
      const uri =
        vehContract?.web_url ??
        (isSuv ? VEHICLE_ASSETS.suv : (VEHICLE_ASSETS[vClass] ?? VEHICLE_ASSETS.passenger));
      const vehScale = contractScale(vehContract, 1);
      const meta: SelectedEntity = {
        category: 'Phương tiện giao thông',
        id,
        label: `Phương tiện ${id}`,
        followable: true,
        geo: v.position,
        fields: [
          { key: 'Mã xe', value: id },
          { key: 'Loại xe', value: v.type_id === 'car' || v.type_id === 'passenger' ? 'Ô tô con' : v.type_id === 'motorcycle' ? 'Xe máy' : v.type_id === 'bus' ? 'Xe buýt' : v.type_id === 'truck' ? 'Xe tải' : v.type_id },
          { key: 'Làn hiện tại', value: v.lane_id },
          { key: 'Tốc độ', value: `${(Number(v.speed_mps) * 3.6).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} km/h (${Number(v.speed_mps).toFixed(1)} m/s)` },
          { key: 'Hướng di chuyển', value: `${Number(v.heading_deg).toFixed(0)}°` },
          { key: 'Nguồn dữ liệu', value: tProvenance('SUMO_LIVE_WS_V2') },
        ],
      };
      let ent = this.vehicles.get(id);
      if (!ent) {
        ent = this.viewer.entities.add({
          id: `veh-${id}`,
          position: endPos,
          orientation,
          model: { uri, scale: vehScale, minimumPixelSize: 8 },
          properties: { refluxMeta: meta },
          show: this.layers.vehicles,
        });
        this.vehicles.set(id, ent);
      } else {
        const curPos = ent.position.getValue(this.viewer.clock.currentTime);
        if (curPos && C.Cartesian3.distance(curPos, endPos) < 40) {
          this.vehMotion.set(id, { start: C.Cartesian3.clone(curPos), end: endPos, at: now });
        } else {
          ent.position = endPos;
          this.vehMotion.delete(id);
        }
        ent.orientation = orientation;
        ent.show = this.layers.vehicles;
        ent.properties.refluxMeta = meta;
      }
    }
    for (const [id, ent] of this.vehicles) {
      if (!seenVeh.has(id)) {
        this.viewer.entities.remove(ent);
        this.vehicles.delete(id);
        this.vehMotion.delete(id);
        if (this.followId === id) this.stopFollow();
      }
    }

    // Signals color readback
    for (const [tlsId, s] of signals) {
      const list = this.signalByTls.get(tlsId);
      if (!list) continue;
      for (const rec of list) {
        const ch = s.state?.[Number(rec.h.link_index)];
        const meaning = ch === 'G' || ch === 'g' ? 'Xanh' : ch === 'r' ? 'Đỏ' : ch === 'y' || ch === 'Y' ? 'Vàng' : 'Không sáng';
        rec.entity.point.color =
          ch === 'G' || ch === 'g'
            ? C.Color.LIME
            : ch === 'r'
              ? C.Color.RED
              : ch === 'y' || ch === 'Y'
                ? C.Color.YELLOW
                : C.Color.DARKSLATEGRAY;
        const old = rec.entity.properties?.refluxMeta?.getValue?.() as SelectedEntity | undefined;
        if (old) {
          rec.entity.properties.refluxMeta = {
            ...old,
            fields: [
              { key: 'Bộ điều khiển', value: tlsId },
              { key: 'Pha hiện tại', value: String(s.phase ?? '—') },
              { key: 'Tín hiệu làn', value: meaning },
              { key: 'Chỉ số làn tín hiệu', value: String(rec.h.link_index) },
              { key: 'Nguồn gốc', value: tProvenance('MAP_NATIVE_BOUND') },
            ],
          };
        }
      }
    }

    // F07 #6 & #7: Live UAVs using ACTUAL runtime altitude (grounded when READY/IDLE/CHARGING)
    const seenUav = new Set<string>();
    for (const [uid, u] of uavs) {
      if (!u.position || u.position.length < 3) continue;
      seenUav.add(uid);
      const uState = String(u.state || 'READY').toUpperCase();
      const airborne = AIRBORNE_STATES.has(uState);
      const isCmd = String(u.role).toUpperCase().includes('COMMAND');
      const rawAlt = Number(u.position[2] ?? 0);
      const alt = airborne ? Math.max(2, rawAlt) : Math.max(0.6, rawAlt);
      const posAir = this.cart([u.position[0], u.position[1], alt]);
      const posGround = this.cart([u.position[0], u.position[1], 0.4]);
      const meta: SelectedEntity = {
        category: tUavRole(String(u.role)),
        id: uid,
        label: uid,
        followable: true,
        geo: [u.position[0], u.position[1], alt],
        fields: [
          { key: 'Mã UAV', value: uid },
          { key: 'Vai trò', value: tUavRole(String(u.role)) },
          { key: 'Trạng thái bay', value: tStatus(uState) },
          { key: 'Mức pin', value: `${Number(u.battery_pct ?? 0).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}%` },
          { key: 'Độ cao thực tế', value: `${rawAlt.toLocaleString('vi-VN', { maximumFractionDigits: 1 })} m` },
          { key: 'Nhiệm vụ hiện tại', value: u.mission_id ? String(u.mission_id) : 'Chưa giao nhiệm vụ' },
          { key: 'Trạm phụ trách', value: String(u.station_id ?? '—') },
        ],
      };
      let rec = this.uavs.get(uid);
      const camAlt = Math.max(0.2, alt + UAV_CAMERA_OFFSET_M);
      const posCam = this.cart([u.position[0], u.position[1], camAlt]);
      const posCamLens = offsetPositionEnu(posCam, 0, 0.38, -0.1, C);
      if (!rec) {
        const uavContract = this.resolveAssetContract(isCmd ? 'COMMAND_UAV' : 'MEMBER_UAV');
        const uavCamContract = this.resolveAssetContract('UAV_CAMERA');
        const uavUrl = uavContract?.web_url || '/assets/visual_v2/quadcopter.glb';
        const uavScale = contractScale(uavContract, isCmd ? 1.35 : 1.0);
        const uavOri = contractOrientation(posAir, uavContract, C, 0);
        const entity = this.viewer.entities.add({
          id: `uav-${uid}`,
          position: posAir,
          orientation: uavOri,
          model: {
            uri: uavUrl,
            scale: uavScale,
            minimumPixelSize: 22,
          },
          point: {
            pixelSize: 10,
            color: C.Color.fromCssColorString(isCmd ? '#2563eb' : '#0f766e'),
            outlineColor: C.Color.WHITE,
            outlineWidth: 1,
          },
          label: {
            text: isCmd ? `UAV chỉ huy` : uid.split('-').slice(-2).join('-'),
            font: '600 11px Segoe UI, sans-serif',
            fillColor: C.Color.WHITE,
            outlineColor: C.Color.fromCssColorString('#142642'),
            outlineWidth: 3,
            style: C.LabelStyle.FILL_AND_OUTLINE,
            pixelOffset: new C.Cartesian2(0, -22),
            distanceDisplayCondition: new C.DistanceDisplayCondition(0, 900),
            show: this.selectedId === uid || airborne,
          },
          properties: {
            refluxMeta: meta,
            refluxAssetKey: isCmd ? 'COMMAND_UAV' : 'MEMBER_UAV',
            refluxScale: uavScale,
          },
          show: this.layers.uavs,
        });
        const camera = this.viewer.entities.add({
          id: `uav-camera-${uid}`,
          position: posCam,
          ellipsoid: {
            radii: new C.Cartesian3(0.45, 0.45, 0.38),
            material: C.Color.fromCssColorString('#111827'),
            outline: true,
            outlineColor: C.Color.fromCssColorString('#60a5fa'),
          },
          properties: {
            refluxParentUav: uid,
            refluxAttachment: uavCamContract?.attachment ?? 'parent_uav',
            refluxOffsetZ: UAV_CAMERA_OFFSET_M,
            refluxAssetKey: 'UAV_CAMERA',
          },
          show: this.layers.uavs,
        });
        const cameraLens = this.viewer.entities.add({
          id: `uav-camera-lens-${uid}`,
          position: posCamLens,
          cylinder: {
            length: 0.35,
            topRadius: 0.2,
            bottomRadius: 0.22,
            material: C.Color.fromCssColorString('#38bdf8'),
          },
          properties: {
            refluxParentUav: uid,
            refluxAttachment: 'parent_uav',
          },
          show: this.layers.uavs,
        });
        const drop = this.viewer.entities.add({
          polyline: {
            positions: [posGround, posAir],
            width: 1.5,
            material: C.Color.fromCssColorString(isCmd ? '#1d4ed8' : '#0f766e').withAlpha(0.7),
          },
          show: this.layers.uavs && airborne,
        });
        const disc = this.viewer.entities.add({
          position: posGround,
          ellipse: {
            semiMajorAxis: 45,
            semiMinorAxis: 45,
            material: C.Color.fromCssColorString(isCmd ? '#2563eb' : '#0f766e').withAlpha(0.16),
            outline: true,
            outlineColor: C.Color.fromCssColorString(isCmd ? '#2563eb' : '#0f766e').withAlpha(0.6),
          },
          show: this.layers.uavs && airborne,
        });
        const trailPos = [posAir];
        const trail = this.viewer.entities.add({
          polyline: {
            positions: trailPos,
            width: 2,
            material: C.Color.fromCssColorString('#0f766e').withAlpha(0.8),
          },
          show: this.layers.uavs && airborne,
        });
        rec = { entity, camera, cameraLens, drop, disc, trail, trailPos, state: uState };
        this.uavs.set(uid, rec);
      } else {
        rec.state = uState;
        rec.entity.position = posAir;
        rec.camera.position = posCam;
        rec.cameraLens.position = posCamLens;
        rec.entity.properties.refluxMeta = meta;
        if (rec.entity.label) rec.entity.label.show = this.selectedId === uid || airborne;
        rec.drop.polyline.positions = [posGround, posAir];
        rec.disc.position = posGround;
        if (airborne) {
          const last = rec.trailPos[rec.trailPos.length - 1];
          if (!last || C.Cartesian3.distance(last, posAir) > 2) {
            rec.trailPos.push(posAir);
            if (rec.trailPos.length > 60) rec.trailPos.shift();
            rec.trail.polyline.positions = [...rec.trailPos];
          }
        }
        rec.entity.show = this.layers.uavs;
        rec.camera.show = this.layers.uavs;
        rec.cameraLens.show = this.layers.uavs;
        rec.drop.show = this.layers.uavs && airborne;
        rec.disc.show = this.layers.uavs && airborne;
        rec.trail.show = this.layers.uavs && airborne;
      }
    }
    for (const [uid, rec] of this.uavs) {
      if (!seenUav.has(uid)) {
        this.viewer.entities.remove(rec.entity);
        this.viewer.entities.remove(rec.camera);
        this.viewer.entities.remove(rec.cameraLens);
        this.viewer.entities.remove(rec.drop);
        this.viewer.entities.remove(rec.disc);
        this.viewer.entities.remove(rec.trail);
        this.uavs.delete(uid);
        if (this.followId === uid) this.stopFollow();
      }
    }

    this.viewer.scene.requestRender();
  }

  setOverlayDevices(items: OverlayDevice[]): void {
    if (this.viewer.isDestroyed()) return;
    if (this.assetContracts.size === 0) {
      this.pendingOverlayDevices = items;
    }
    for (const row of this.devices.values()) {
      for (const ent of row.entities) this.viewer.entities.remove(ent);
    }
    this.devices.clear();

    for (const d of items) {
      if (!d.geo || d.geo.length < 2) continue;
      const layer = deviceLayer(d.device_type);
      if (!layer) continue;
      const style = deviceProxyStyle(d.device_type);
      const contract = this.resolveAssetContract(d.device_type);
      const modelUrl = contract?.web_url || style.useModel;
      const repType = contract?.representation_type || (style.placeholder ? 'procedural' : 'model');
      const groundZ = repType === 'procedural' ? (d.geo[2] ?? 0) : (d.geo[2] ?? 4);
      const pos = this.cart([d.geo[0], d.geo[1], groundZ]);
      const fields: Array<{ key: string; value: string }> = [
        { key: 'Mã thiết bị', value: d.device_id },
        { key: 'Loại thiết bị', value: d.device_type },
        { key: 'Trạng thái', value: tStatus(d.operational_state) },
        { key: 'Sức khỏe', value: tStatus(d.health_state) },
        { key: 'Kết nối', value: tStatus(d.connectivity_state) },
        { key: 'Trạm / Cụm', value: String(d.station_id ?? d.cluster_id ?? '—') },
        { key: 'Nguồn gốc', value: tProvenance(d.source_provenance ?? 'SIMULATED') },
        { key: 'Mô hình 3D', value: repType === 'procedural' ? 'Hình học thủ tục' : 'Mô hình GLB' },
      ];
      if (d.battery_pct != null) fields.push({ key: 'Mức pin', value: `${Number(d.battery_pct).toFixed(1)}%` });
      if (d.mission_id) fields.push({ key: 'Nhiệm vụ', value: String(d.mission_id) });
      const meta: SelectedEntity = {
        category: d.device_type,
        id: d.device_id,
        label: d.display_name || d.device_id,
        followable: false,
        geo: d.geo,
        fields,
      };
      const show = this.layers[layer] !== false;
      const entities: any[] = [];
      if (modelUrl && repType !== 'procedural') {
        const appliedScale = contractScale(contract, 1.4);
        const ori = contractOrientation(pos, contract, C, 0);
        const entity = this.viewer.entities.add({
          id: `dev-${d.device_id}`,
          position: pos,
          orientation: ori,
          properties: {
            refluxMeta: meta,
            refluxAssetKey: contract?.registry_key ?? d.device_type,
            refluxScale: appliedScale,
          },
          show,
          model: {
            uri: modelUrl,
            scale: appliedScale,
            minimumPixelSize: 18,
          },
          point: {
            pixelSize: style.size,
            color: C.Color.fromCssColorString(style.color),
            outlineColor: C.Color.WHITE,
            outlineWidth: 1.5,
            distanceDisplayCondition: new C.DistanceDisplayCondition(0, 6000),
          },
        });
        entities.push(entity);
      } else {
        const parts = buildProceduralParts(d.device_type, pos, C);
        for (const part of parts) {
          const id = part.suffix ? `dev-${d.device_id}-${part.suffix}` : `dev-${d.device_id}`;
          const entity = this.viewer.entities.add({
            id,
            ...part.spec,
            properties: {
              refluxMeta: meta,
              refluxAssetKey: contract?.registry_key ?? d.device_type,
              refluxProceduralPart: part.suffix || 'root',
            },
            show,
          });
          entities.push(entity);
        }
      }
      this.devices.set(d.device_id, { entity: entities[0], entities, layer, meta: d });
    }
    this.viewer.scene.requestRender();
    this.emitMetrics();
  }

  setEventMarkers(items: Array<{ id: string; label: string; status: string; geo: [number, number, number] }>): void {
    if (this.viewer.isDestroyed()) return;
    const keep = new Set<string>();
    for (const item of items) {
      keep.add(item.id);
      const color =
        item.status === 'ACTIVE'
          ? '#dc2626'
          : item.status === 'SCHEDULED'
            ? '#2563eb'
            : item.status === 'RESTORED'
              ? '#16a34a'
              : '#64748b';
      const pos = this.cart(item.geo);
      const existing = this.eventMarkers.get(item.id);
      if (existing) {
        existing.position = pos;
        existing.point.color = C.Color.fromCssColorString(color);
        continue;
      }
      const ent = this.viewer.entities.add({
        id: `evt-marker-${item.id}`,
        position: pos,
        point: {
          pixelSize: 13,
          color: C.Color.fromCssColorString(color),
          outlineColor: C.Color.WHITE,
          outlineWidth: 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
        label: {
          text: item.label,
          font: '600 11px "Segoe UI", sans-serif',
          fillColor: C.Color.fromCssColorString('#0f172a'),
          showBackground: true,
          backgroundColor: C.Color.fromCssColorString('rgba(255,255,255,0.9)'),
          pixelOffset: new C.Cartesian2(0, -18),
          distanceDisplayCondition: new C.DistanceDisplayCondition(0, 2500),
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
      });
      this.eventMarkers.set(item.id, ent);
    }
    for (const [id, ent] of this.eventMarkers) {
      if (!keep.has(id)) {
        this.viewer.entities.remove(ent);
        this.eventMarkers.delete(id);
      }
    }
    this.viewer.scene.requestRender();
  }

  resize(): void {
    if (!this.viewer.isDestroyed()) {
      this.viewer.resize();
      this.updateCameraScale();
      this.viewer.scene.requestRender();
    }
  }

  dispose(): void {
    this.clearScene();
    window.cancelAnimationFrame(this.rafId);
    window.clearInterval(this.fpsTimer);
    window.clearTimeout(this.moveTimer);
    if (!this.viewer.isDestroyed()) {
      this.viewer.destroy();
    }
  }
}
