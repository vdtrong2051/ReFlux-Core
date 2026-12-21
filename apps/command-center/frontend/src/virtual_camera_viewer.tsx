/**
 * OC-06F.2 — Single-Camera Virtual Surveillance Viewer for Command Center.
 *
 * Mounts ONE reusable Cesium 3D viewer while CamerasModule is open (disposed on unmount).
 * Uses same-origin `/cesium/Cesium.js`, compiled `/scene/*` geometry tiles (incl. real
 * `buildings` & `structures` blocker meshes for ray-triangle occlusion), and live
 * SessionClient telemetry (vehicles, signals, UAVs).
 *
 * No static screenshots, no prerecorded video, no fabricated detections.
 * All projected bounding boxes are explicitly labeled `SIMULATED_CAMERA_PROJECTION`.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import type { SignalStateV2, UavStateV2, VehiclePoseV2 } from '../../../../shared/contracts/session_v1';
import {
  decodeBlockerTile,
  evaluateVirtualCamera,
  geoDeltaToEnu,
  resolveVirtualCameraPose,
  type CameraMode,
  type CandidateVehicleInput,
  type SceneBlockerTile,
  type Tuple3,
  type VirtualCameraEvaluation,
  type VirtualCameraPose,
} from '../../../../shared/camera/virtual_camera';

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
}

let cesiumScriptPromise: Promise<any> | null = null;
function loadCesium(): Promise<any> {
  if ((window as any).Cesium) return Promise.resolve((window as any).Cesium);
  if (cesiumScriptPromise) return cesiumScriptPromise;
  cesiumScriptPromise = new Promise((resolve, reject) => {
    // Load Cesium widgets CSS once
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
    script.onload = () => {
      if ((window as any).Cesium) resolve((window as any).Cesium);
      else reject(new Error('CESIUM_GLOBAL_MISSING'));
    };
    script.onerror = () => reject(new Error('CESIUM_LOAD_FAILED'));
    document.head.appendChild(script);
  });
  return cesiumScriptPromise;
}

function headingPitchToCesiumRadians(headingDeg: number, pitchDeg: number, rollDeg: number, C: any) {
  return {
    heading: C.Math.toRadians(headingDeg),
    pitch: C.Math.toRadians(pitchDeg),
    roll: C.Math.toRadians(rollDeg),
  };
}

export function VirtualCameraViewer({
  device,
  mode,
  onModeChange,
  vehicles,
  uavs,
  signals,
  runId,
  mapId,
  mapRevision,
  simulationMs,
  onClose,
}: {
  device: VirtualCamSelectedDevice;
  mode: CameraMode;
  onModeChange: (m: CameraMode) => void;
  vehicles: Map<string, VehiclePoseV2>;
  uavs: Map<string, UavStateV2>;
  signals: Map<string, SignalStateV2>;
  runId: string | null;
  mapId: string | null;
  mapRevision: string | null;
  simulationMs: number | null;
  onClose?: () => void;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewerRef = useRef<any>(null);
  const primitivesRef = useRef<any>(null);
  const manifestRef = useRef<SceneManifest | null>(null);
  const loadedRevRef = useRef<string | null>(null);
  const loadedTilesRef = useRef<Map<string, any>>(new Map());
  const blockerTilesRef = useRef<Map<string, SceneBlockerTile>>(new Map());
  const vehEntitiesRef = useRef<Map<string, any>>(new Map());
  const uavEntitiesRef = useRef<Map<string, any>>(new Map());
  const tileLoadingRef = useRef<Set<string>>(new Set());
  const serialRef = useRef(0);

  const [cesiumReady, setCesiumReady] = useState(false);
  const [cesiumError, setCesiumError] = useState<string | null>(null);
  const [manifestVersion, setManifestVersion] = useState(0);
  const [blockerCount, setBlockerCount] = useState(0);
  const [geometryAvailable, setGeometryAvailable] = useState(false);
  const framesRenderedRef = useRef(0);
  const [evalResult, setEvalResult] = useState<VirtualCameraEvaluation | null>(null);

  const viewW = 960;
  const viewH = 540;
  const aspect = viewW / viewH;

  // Match parent UAV telemetry if UAV_CAMERA
  const parentUav = useMemo(() => {
    if (device.device_type !== 'UAV_CAMERA' && mode === 'FIXED_CCTV') return null;
    const pid = device.parent_device_id;
    if (!pid) return null;
    const live = uavs.get(pid);
    if (!live || !live.position || live.position.length < 3) return null;
    return {
      uav_id: pid,
      geo: [live.position[0], live.position[1], live.position[2]] as Tuple3,
      heading_deg: Number((live as any).heading_deg ?? 0),
      state: String(live.state ?? 'READY'),
      connectivity_state: String((live as any).connectivity_state ?? 'ONLINE'),
      last_sim_ms: (live as any).last_sim_ms ?? simulationMs,
    };
  }, [device.device_type, device.parent_device_id, mode, uavs, simulationMs]);

  const pose: VirtualCameraPose = useMemo(() => {
    const cfgGeo: Tuple3 = device.geo && device.geo.length >= 2
      ? [device.geo[0], device.geo[1], device.geo[2] ?? 10]
      : [108.2208, 16.0678, 10];
    const cfgOri: Tuple3 = device.orientation_deg && device.orientation_deg.length >= 2
      ? [device.orientation_deg[0], device.orientation_deg[1], device.orientation_deg[2] ?? 0]
      : [0, mode === 'UAV_NADIR' ? -89 : -15, 0];
    return resolveVirtualCameraPose({
      camera_id: device.device_id,
      device_type: device.device_type,
      mode: device.device_type === 'FIXED_CAMERA' ? 'FIXED_CCTV' : mode,
      run_id: runId,
      map_id: mapId,
      map_revision: mapRevision,
      parent_uav_id: device.parent_device_id ?? null,
      configured_geo: cfgGeo,
      configured_orientation_deg: cfgOri,
      fov_h_deg: device.fov_h_deg,
      range_m: device.range_m,
      aspect,
      connectivity_state: device.connectivity_state ?? 'ONLINE',
      now_sim_ms: simulationMs,
      sample_sim_ms: simulationMs,
      parent_uav: parentUav,
    });
  }, [device, mode, runId, mapId, mapRevision, simulationMs, parentUav, aspect]);

  // Mount single Cesium viewer once; dispose cleanly on unmount
  useEffect(() => {
    let alive = true;
    loadCesium()
      .then((C) => {
        if (!alive || !hostRef.current || viewerRef.current) return;
        const viewer = new C.Viewer(hostRef.current, {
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
        primitivesRef.current = scene.primitives.add(new C.PrimitiveCollection());
        scene.postRender.addEventListener(() => {
          framesRenderedRef.current += 1;
        });
        viewerRef.current = viewer;
        setCesiumReady(true);
      })
      .catch((err) => {
        if (alive) setCesiumError(String(err));
      });
    return () => {
      alive = false;
      serialRef.current += 1;
      if (viewerRef.current && !viewerRef.current.isDestroyed()) {
        viewerRef.current.destroy();
      }
      viewerRef.current = null;
      primitivesRef.current = null;
      loadedTilesRef.current.clear();
      blockerTilesRef.current.clear();
      vehEntitiesRef.current.clear();
      uavEntitiesRef.current.clear();
      tileLoadingRef.current.clear();
      delete (window as any).__refluxVirtualCam;
    };
  }, []);

  // Load / reset scene manifest on mapRevision change
  useEffect(() => {
    if (!cesiumReady || !viewerRef.current || !mapRevision) return;
    if (loadedRevRef.current === mapRevision && manifestRef.current) return;
    loadedRevRef.current = mapRevision;
    const mySerial = ++serialRef.current;

    const viewer = viewerRef.current;
    const prims = primitivesRef.current;
    prims?.removeAll?.();
    viewer.entities.removeAll();
    loadedTilesRef.current.clear();
    blockerTilesRef.current.clear();
    vehEntitiesRef.current.clear();
    uavEntitiesRef.current.clear();
    tileLoadingRef.current.clear();
    manifestRef.current = null;
    setBlockerCount(0);
    setGeometryAvailable(false);
    setEvalResult(null);

    fetch(`/scene/scene.json?t=${encodeURIComponent(mapRevision)}`, { credentials: 'same-origin' })
      .then((r) => {
        if (!r.ok) throw new Error(`SCENE_HTTP_${r.status}`);
        return r.json();
      })
      .then((manifest: SceneManifest) => {
        if (mySerial !== serialRef.current || !viewerRef.current || viewerRef.current.isDestroyed()) return;
        manifestRef.current = manifest;
        setManifestVersion((v) => v + 1);
        setCesiumError(null);
      })
      .catch((err) => {
        if (mySerial === serialRef.current) setCesiumError(`Không tải được scene: ${String(err)}`);
      });
  }, [cesiumReady, mapRevision]);

  // Load local scene tiles & building/structure blocker meshes around current camera pose
  useEffect(() => {
    if (!cesiumReady || !viewerRef.current || !manifestRef.current || pose.availability !== 'AVAILABLE') return;
    const C = (window as any).Cesium;
    const viewer = viewerRef.current;
    const manifest = manifestRef.current;
    if (manifest.native_revision !== mapRevision) return;
    const mySerial = serialRef.current;

    const center = C.Cartesian3.fromDegrees(pose.position_wgs84[0], pose.position_wgs84[1], pose.position_wgs84[2]);
    const radius = Math.max(160, pose.far_m * 1.45);
    const wanted = manifest.tiles.filter((t) => {
      if (t.layer.startsWith('overview_')) return false;
      const d = C.Cartesian3.distance(new C.Cartesian3(...t.origin), center) - t.radius;
      return d <= radius;
    });

    const missing = wanted.filter((t) => !loadedTilesRef.current.has(t.path) && !tileLoadingRef.current.has(t.path)).slice(0, 60);
    if (missing.length === 0) {
      setGeometryAvailable(true);
      setBlockerCount(blockerTilesRef.current.size);
      return;
    }

    const rev = encodeURIComponent(manifest.native_revision);
    Promise.all(
      missing.map(async (t) => {
        tileLoadingRef.current.add(t.path);
        try {
          const resp = await fetch(`/scene/${t.path}?r=${rev}`, { credentials: 'same-origin' });
          if (!resp.ok || mySerial !== serialRef.current || !viewerRef.current || viewerRef.current.isDestroyed()) return;
          const buf = await resp.arrayBuffer();
          if (mySerial !== serialRef.current || !viewerRef.current || viewerRef.current.isDestroyed()) return;

          // Keep real building/structure geometry for ray-triangle occlusion
          if (t.layer === 'buildings' || t.layer === 'structures') {
            const bt = decodeBlockerTile(t, buf);
            if (bt) blockerTilesRef.current.set(t.path, bt);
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
          });
          primitivesRef.current?.add(prim);
          loadedTilesRef.current.set(t.path, prim);
        } finally {
          tileLoadingRef.current.delete(t.path);
        }
      }),
    ).then(() => {
      if (mySerial !== serialRef.current || !viewerRef.current || viewerRef.current.isDestroyed()) return;
      setBlockerCount(blockerTilesRef.current.size);
      setGeometryAvailable(true);
      viewer.scene.requestRender();
    });
  }, [cesiumReady, mapRevision, manifestVersion, pose.camera_id, pose.mode, pose.availability, pose.position_wgs84[0], pose.position_wgs84[1], pose.far_m]);

  // Apply camera pose, sync live vehicles/UAVs, evaluate visibility/occlusion/projection
  useEffect(() => {
    if (!cesiumReady || !viewerRef.current || viewerRef.current.isDestroyed()) return;
    const C = (window as any).Cesium;
    const viewer = viewerRef.current;

    if (pose.availability === 'AVAILABLE') {
      const dest = C.Cartesian3.fromDegrees(pose.position_wgs84[0], pose.position_wgs84[1], pose.position_wgs84[2]);
      viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
      viewer.camera.frustum.fov = C.Math.toRadians(pose.fov_h_deg);
      viewer.camera.frustum.near = pose.near_m;
      viewer.camera.frustum.far = Math.max(500, pose.far_m * 4);
      viewer.camera.setView({
        destination: dest,
        orientation: headingPitchToCesiumRadians(pose.orientation_deg[0], pose.orientation_deg[1], pose.orientation_deg[2], C),
      });
    }

    // Sync live vehicles inside reasonable radius for rendering performance
    const seenVeh = new Set<string>();
    const candidates: CandidateVehicleInput[] = [];
    for (const [id, v] of vehicles) {
      if (!v.position || v.position.length < 2) continue;
      const geo: Tuple3 = [v.position[0], v.position[1], v.position[2] ?? 0];
      const rel = geoDeltaToEnu(pose.position_wgs84, geo);
      const dist = Math.hypot(rel[0], rel[1], rel[2]);
      candidates.push({ id, type_id: String(v.type_id ?? 'passenger'), geo, heading_deg: Number(v.heading_deg ?? 0), speed_mps: Number(v.speed_mps ?? 0) });
      if (dist > Math.max(250, pose.far_m * 1.5)) continue;
      seenVeh.add(id);
      const pos = C.Cartesian3.fromDegrees(geo[0], geo[1], geo[2]);
      const ori = C.Transforms.headingPitchRollQuaternion(pos, new C.HeadingPitchRoll(C.Math.toRadians((v.heading_deg ?? 0) - 90), 0, 0));
      const vClass = v.type_id === 'car' ? 'passenger' : v.type_id;
      const uri = vClass === 'passenger' && /[048]$/.test(id) ? VEH_MODELS.suv : (VEH_MODELS[vClass] ?? VEH_MODELS.passenger);
      let ent = vehEntitiesRef.current.get(id);
      if (!ent) {
        ent = viewer.entities.add({
          id: `vcam-veh-${id}`,
          position: pos,
          orientation: ori,
          model: { uri, scale: 1, minimumPixelSize: 8 },
        });
        vehEntitiesRef.current.set(id, ent);
      } else {
        ent.position = pos;
        ent.orientation = ori;
      }
    }
    for (const [id, ent] of vehEntitiesRef.current) {
      if (!seenVeh.has(id)) {
        viewer.entities.remove(ent);
        vehEntitiesRef.current.delete(id);
      }
    }

    // Sync other UAVs (exclude own parent UAV so FPV/Nadir never self-occludes!)
    const seenUav = new Set<string>();
    for (const [uid, u] of uavs) {
      if (uid === pose.parent_uav_id || !u.position || u.position.length < 3) continue;
      seenUav.add(uid);
      const pos = C.Cartesian3.fromDegrees(u.position[0], u.position[1], Math.max(0.5, u.position[2]));
      let ent = uavEntitiesRef.current.get(uid);
      if (!ent) {
        ent = viewer.entities.add({
          id: `vcam-uav-${uid}`,
          position: pos,
          model: { uri: '/assets/visual_v2/quadcopter.glb', scale: 1, minimumPixelSize: 18 },
        });
        uavEntitiesRef.current.set(uid, ent);
      } else {
        ent.position = pos;
      }
    }
    for (const [uid, ent] of uavEntitiesRef.current) {
      if (!seenUav.has(uid)) {
        viewer.entities.remove(ent);
        uavEntitiesRef.current.delete(uid);
      }
    }

    // Evaluate bounded frustum + occlusion + projection
    const blockers = geometryAvailable ? Array.from(blockerTilesRef.current.values()) : null;
    const ev = evaluateVirtualCamera(pose, candidates, blockers, {
      geometryAvailable,
      width: viewW,
      height: viewH,
      coverageRays: 25,
    });
    setEvalResult(ev);

    viewer.scene.requestRender();
    viewer.scene.render();

    // Read-only verification hook for Task D
    (window as any).__refluxVirtualCam = {
      getState: () => {
        const cam = viewer.camera;
        const cp = cam.positionCartographic;
        return {
          pose,
          parent_uav_live: parentUav,
          cesium_camera: cp
            ? {
                lon: Number(C.Math.toDegrees(cp.longitude).toFixed(6)),
                lat: Number(C.Math.toDegrees(cp.latitude).toFixed(6)),
                alt_m: Number(cp.height.toFixed(3)),
                heading_deg: Number(((C.Math.toDegrees(cam.heading) % 360) + 360) % 360),
                pitch_deg: Number(C.Math.toDegrees(cam.pitch).toFixed(2)),
                roll_deg: Number(C.Math.toDegrees(cam.roll).toFixed(2)),
              }
            : null,
          loaded_scene_tiles: loadedTilesRef.current.size,
          blocker_tiles: blockerTilesRef.current.size,
          rendered_vehicles: vehEntitiesRef.current.size,
          rendered_uavs: uavEntitiesRef.current.size,
          frames_rendered: framesRenderedRef.current,
          geometry_available: geometryAvailable,
          evaluation: ev,
          signals_count: signals.size,
        };
      },
      evaluateSynthetic: (testPose: VirtualCameraPose, testVehicles: CandidateVehicleInput[], testBlockers: SceneBlockerTile[] | null, geomAvail: boolean) =>
        evaluateVirtualCamera(testPose, testVehicles, testBlockers, { geometryAvailable: geomAvail, width: viewW, height: viewH }),
    };
  }, [cesiumReady, pose, vehicles, uavs, signals, geometryAvailable, blockerCount, manifestVersion]);

  const cov = evalResult?.coverage;
  const miniSize = 180;
  const miniScale = (miniSize * 0.44) / Math.max(20, pose.far_m);
  const toMini = (e: number, n: number) => `${(miniSize / 2 + e * miniScale).toFixed(1)},${(miniSize / 2 - n * miniScale).toFixed(1)}`;

  const isUav = device.device_type === 'UAV_CAMERA';

  return (
    <div className="cc-card" data-virtual-camera={device.device_id} style={{ padding: 12, marginTop: 12 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <strong className="cc-mono">{pose.camera_id}</strong>
          <span className={`cc-pill ${pose.availability === 'AVAILABLE' ? 'ok' : 'bad'}`}>
            {pose.availability === 'AVAILABLE' ? 'TRỰC TIẾP (3D SCENE)' : pose.availability}
          </span>
          <span className="cc-pill info">{pose.mode}</span>
          <span className="muted" style={{ fontSize: 11.5 }}>
            {pose.timestamp_sim_ms != null ? `sim ${(pose.timestamp_sim_ms / 1000).toFixed(1)}s` : 'chưa có mốc sim'} · {mapId?.toUpperCase() ?? '—'}
          </span>
        </div>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {isUav ? (
            <>
              <button type="button" className={`cc-btn-sm${mode === 'UAV_FPV' ? ' active' : ''}`} onClick={() => onModeChange('UAV_FPV')}>
                UAV FPV
              </button>
              <button type="button" className={`cc-btn-sm${mode === 'UAV_NADIR' ? ' active' : ''}`} onClick={() => onModeChange('UAV_NADIR')}>
                UAV Nadir
              </button>
            </>
          ) : (
            <span className="muted" style={{ fontSize: 11.5 }}>Chế độ cố định (CCTV)</span>
          )}
          {onClose && (
            <button type="button" className="cc-btn-sm" onClick={onClose}>Đóng</button>
          )}
        </div>
      </div>

      {cesiumError && (
        <div className="cc-notice bad" style={{ marginBottom: 8 }}>{cesiumError}</div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 210px', gap: 12, alignItems: 'start' }}>
        {/* Live Cesium Viewport + SVG Perception Overlay */}
        <div style={{ position: 'relative', width: '100%', aspectRatio: '16 / 9', background: '#0f172a', borderRadius: 6, overflow: 'hidden', border: '1px solid #cbd5e1' }}>
          <div ref={hostRef} style={{ position: 'absolute', inset: 0 }} />

          {pose.availability === 'AVAILABLE' && evalResult && (
            <svg
              viewBox={`0 0 ${viewW} ${viewH}`}
              preserveAspectRatio="none"
              style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', pointerEvents: 'none' }}
            >
              {evalResult.detections.map((d) => {
                if (!d.bbox_px) return null;
                const [x0, y0, x1, y1] = d.bbox_px;
                const w = Math.max(8, x1 - x0);
                const h = Math.max(8, y1 - y0);
                return (
                  <g key={d.id}>
                    <rect x={x0} y={y0} width={w} height={h} fill="rgba(34,197,94,0.10)" stroke="#22c55e" strokeWidth={2} />
                    <rect x={x0} y={Math.max(0, y0 - 16)} width={Math.max(66, w)} height={16} fill="rgba(15,23,42,0.82)" />
                    <text x={x0 + 4} y={Math.max(11, y0 - 4)} fill="#86efac" fontSize="11" fontFamily="monospace">
                      {d.type_id} · {d.distance_m.toFixed(0)}m
                    </text>
                  </g>
                );
              })}
              <rect x={8} y={8} width={278} height={22} rx={3} fill="rgba(15,23,42,0.78)" />
              <text x={16} y={23} fill="#e2e8f0" fontSize="11" fontFamily="monospace">
                SIMULATED_CAMERA_PROJECTION · {evalResult.detections.length} xe thấy rõ
              </text>
            </svg>
          )}

          {pose.availability !== 'AVAILABLE' && (
            <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', background: 'rgba(15,23,42,0.86)', color: '#f8fafc', padding: 20, textAlign: 'center' }}>
              <strong style={{ fontSize: 15, marginBottom: 4 }}>CAMERA KHÔNG KHẢ DỤNG ({pose.availability})</strong>
              <span style={{ fontSize: 12.5, color: '#cbd5e1' }}>
                Lý do: {pose.reason}. Không dựng luồng video hay hộp phát hiện giả lập.
              </span>
            </div>
          )}
        </div>

        {/* Side panel: Coverage Footprint (Nominal vs Occluded) + Counts */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 6, padding: 8 }}>
            <div style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 4 }}>Vùng phủ (Danh nghĩa vs Thực tế)</div>
            <svg width={miniSize} height={miniSize} viewBox={`0 0 ${miniSize} ${miniSize}`} style={{ background: '#0f172a', borderRadius: 4, display: 'block' }}>
              <circle cx={miniSize / 2} cy={miniSize / 2} r={pose.far_m * miniScale} fill="none" stroke="rgba(148,163,184,0.28)" strokeDasharray="3 3" />
              {cov && cov.nominal_polygon_enu.length >= 3 && (
                <polygon
                  points={cov.nominal_polygon_enu.map(([e, n]) => toMini(e, n)).join(' ')}
                  fill="rgba(56,189,248,0.12)"
                  stroke="#38bdf8"
                  strokeDasharray="4 2"
                  strokeWidth={1.2}
                />
              )}
              {cov && geometryAvailable && cov.visible_polygon_enu.length >= 3 && (
                <polygon
                  points={cov.visible_polygon_enu.map(([e, n]) => toMini(e, n)).join(' ')}
                  fill="rgba(20,184,166,0.34)"
                  stroke="#14b8a6"
                  strokeWidth={1.4}
                />
              )}
              {/* Candidate vehicle markers colored by actual classification */}
              {evalResult && evalResult.results.map((r) => {
                const v = vehicles.get(r.id);
                if (!v?.position) return null;
                const rel = geoDeltaToEnu(pose.position_wgs84, [v.position[0], v.position[1], v.position[2] ?? 0]);
                if (Math.hypot(rel[0], rel[1]) > pose.far_m * 1.1) return null;
                const color = r.visibility === 'VISIBLE' ? '#22c55e' : r.visibility === 'OCCLUDED' ? '#ef4444' : r.visibility === 'UNKNOWN' ? '#facc15' : '#94a3b8';
                return <circle key={r.id} cx={miniSize / 2 + rel[0] * miniScale} cy={miniSize / 2 - rel[1] * miniScale} r={2.5} fill={color} />;
              })}
              <circle cx={miniSize / 2} cy={miniSize / 2} r={3.5} fill="#f8fafc" stroke="#2563eb" strokeWidth={1.5} />
            </svg>
            <div style={{ fontSize: 10.5, color: '#475569', marginTop: 4, lineHeight: 1.4 }}>
              Danh nghĩa: {cov ? `${Math.round(cov.nominal_area_m2)} m²` : '—'}<br />
              Thực thấy: {cov && geometryAvailable ? `${Math.round(cov.visible_area_m2)} m²` : 'UNKNOWN'}<br />
              Tile chắn: {blockerCount} ({geometryAvailable ? 'Sẵn sàng' : 'Chưa tải'})
            </div>
          </div>

          <div style={{ fontSize: 11.5, background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 6, padding: 8, lineHeight: 1.55 }}>
            <div><strong>Thấy rõ:</strong> {evalResult?.counts.visible ?? 0}</div>
            <div><strong>Bị che khuất:</strong> {evalResult?.counts.occluded ?? 0}</div>
            <div><strong>Ngoài FOV:</strong> {evalResult?.counts.outside_frustum ?? 0}</div>
            <div><strong>Sau camera:</strong> {evalResult?.counts.behind ?? 0}</div>
            <div><strong>Ngoài tầm:</strong> {evalResult?.counts.out_of_range ?? 0}</div>
            <div><strong>UNKNOWN:</strong> {evalResult?.counts.unknown ?? 0}</div>
          </div>
        </div>
      </div>

      <div style={{ fontSize: 11, color: '#475569', marginTop: 8, display: 'flex', flexWrap: 'wrap', gap: 14 }}>
        <span>Vị trí: <code className="cc-mono">{pose.position_wgs84[0].toFixed(5)}, {pose.position_wgs84[1].toFixed(5)}, {pose.position_wgs84[2].toFixed(1)}m</code></span>
        <span>Hướng: <code className="cc-mono">H={pose.orientation_deg[0].toFixed(1)}° P={pose.orientation_deg[1].toFixed(1)}° R={pose.orientation_deg[2].toFixed(1)}°</code></span>
        <span>FOV: <code className="cc-mono">{pose.fov_h_deg.toFixed(0)}°×{pose.fov_v_deg.toFixed(0)}° · tầm {pose.far_m}m</code></span>
        <span>Phiên/Rev: <code className="cc-mono">{runId ?? '—'} / {mapRevision ?? '—'}</code></span>
      </div>
    </div>
  );
}
