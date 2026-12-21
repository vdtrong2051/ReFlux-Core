/**
 * OC-06E.2 — Traffic Analytics, Camera Monitoring (foundation for virtual surveillance),
 * and Operations / Optimizer control modules.
 */

import { useEffect, useState } from 'react';
import { Icon } from '../../../../shared/ui/icons';
import {
  EVENT_CASE_LABELS,
  OPTIMIZER_MODE_LABELS,
  fmtDurationVi,
  tDeviceType,
  tProvenance,
  tStatus,
} from '../../../../shared/ui/i18n';
import type { SessionClient } from '../../../../shared/ui/sessionClient';
import { HorizontalBars, TimeSeriesChart } from './cc_charts';
import {
  fmtErrorVi,
  fmtSpeed,
  fmtVal,
  type SeriesSample,
  type SpeedUnit,
  type TrafficAnalyticsPayload,
} from './cc_types';
import type { GisOverviewPayload } from './overview_gis';

const CONGESTION_VI: Record<string, string> = {
  NORMAL: 'Bình thường',
  DEVELOPING_CONGESTION: 'Đang hình thành ùn tắc',
  CONGESTED: 'Ùn tắc',
  SEVERE_CONGESTION: 'Ùn tắc nghiêm trọng',
  SPILLBACK: 'Tràn hàng đợi',
  SUSPECTED_INCIDENT: 'Nghi ngờ sự cố',
  CONFIRMED_INCIDENT: 'Đã xác nhận sự cố',
  RECOVERY: 'Đang phục hồi',
};

const OPTIMIZER_MODES = ['DISABLED', 'OBSERVE', 'MANUAL', 'AUTOMATIC'] as const;

export function AnalyticsModule({
  analytics,
  series,
  speedUnit,
  sessionStatus,
}: {
  analytics: TrafficAnalyticsPayload | null;
  series: SeriesSample[];
  speedUnit: SpeedUnit;
  sessionStatus: string;
}) {
  const avail = analytics?.status === 'AVAILABLE';
  const inst = analytics?.instantaneous;
  const cum = analytics?.cumulative;
  const roll = analytics?.rolling_window;
  const trips = analytics?.completed_trips;
  const corridors = analytics?.congestion_distribution?.corridors ?? [];
  const hotEdges = analytics?.congestion_distribution?.hot_edges ?? [];
  const byState = Object.entries(analytics?.congestion_distribution?.by_state ?? {});
  const ev = analytics?.active_event_impact;
  const evLabel = ev?.case ? (EVENT_CASE_LABELS['vi-VN'][ev.case]?.name ?? ev.case) : null;

  return (
    <div className="cc-module-page" data-screen="analytics">
      <div className="cc-module-head">
        <div>
          <h2>Phân tích giao thông</h2>
          <p>Phân biệt rõ số đo tức thời, lũy kế, cửa sổ trượt {fmtVal(analytics?.flow_window_s ?? 60, 0)} giây và chuyến đi đã hoàn tất.</p>
        </div>
        <span className={`cc-pill ${avail ? 'ok' : 'warn'}`}>
          {avail ? `Trực tiếp · ${fmtDurationVi(analytics?.simulation_s ?? 0)}` : `Chờ phiên chạy (${tStatus(sessionStatus)})`}
        </span>
      </div>

      <div className="cc-grid-4">
        <div className="cc-kpi-card">
          <span>Phương tiện hoạt động (tức thời)</span>
          <strong>{avail ? fmtVal(inst?.active_vehicles, 0) : '—'}</strong>
          <small>xe đang lưu thông</small>
        </div>
        <div className="cc-kpi-card">
          <span>Vận tốc trung bình (tức thời)</span>
          <strong>{avail ? fmtSpeed(inst?.avg_speed_kmh, speedUnit) : '—'}</strong>
          <small>tính từ mẫu SUMO</small>
        </div>
        <div className="cc-kpi-card">
          <span>Lưu lượng (cửa sổ trượt)</span>
          <strong>{avail && roll?.flow_veh_per_h != null ? fmtVal(roll.flow_veh_per_h, 1) : '—'}</strong>
          <small>xe/giờ ({fmtVal(analytics?.effective_flow_window_s ?? roll?.window_s ?? 60, 0)} s)</small>
        </div>
        <div className="cc-kpi-card">
          <span>Xe dừng / Hàng đợi (ước lượng)</span>
          <strong>{avail ? fmtVal(inst?.halting_count, 0) : '—'}</strong>
          <small>{avail && inst?.queue_m != null ? `hàng đợi ${fmtVal(inst.queue_m, 1)} m` : 'chưa có mẫu hàng đợi'}</small>
        </div>
      </div>

      <div className="cc-grid-4">
        <div className="cc-kpi-card">
          <span>Xuất phát / Đã tới đích (lũy kế)</span>
          <strong>{avail ? `${fmtVal(cum?.departed, 0)} / ${fmtVal(cum?.arrived, 0)}` : '—'}</strong>
          <small>xe trong phiên hiện tại</small>
        </div>
        <div className="cc-kpi-card">
          <span>Thời gian dừng ước lượng</span>
          <strong>{avail && inst?.total_estimated_stopped_s != null ? fmtDurationVi(inst.total_estimated_stopped_s) : '—'}</strong>
          <small>{avail && inst?.mean_estimated_stopped_s != null ? `TB ${fmtVal(inst.mean_estimated_stopped_s, 1)} s/xe (v < 0,1 m/s)` : 'chưa có dữ liệu'}</small>
        </div>
        <div className="cc-kpi-card">
          <span>Thời gian hành trình (chuyến xong)</span>
          <strong>{avail && trips?.mean_travel_time_s != null ? fmtDurationVi(trips.mean_travel_time_s) : '—'}</strong>
          <small>{trips?.samples ? `${trips.samples} chuyến đã hoàn tất` : 'chưa có chuyến hoàn tất'}</small>
        </div>
        <div className="cc-kpi-card">
          <span>Tác động sự kiện hiện hành</span>
          <strong>{evLabel ? tStatus(ev?.phase) : 'Không có'}</strong>
          <small>{evLabel ? `${evLabel} · ${ev?.affected_lanes.length ?? 0} làn` : 'kịch bản bình thường'}</small>
        </div>
      </div>

      <div className="cc-grid-2">
        <TimeSeriesChart
          title="Phương tiện đang hoạt động"
          unit="xe"
          color="#2563EB"
          digits={0}
          points={series.map((s) => ({ x: s.simS, y: s.activeVehicles }))}
        />
        <TimeSeriesChart
          title={speedUnit === 'mps' ? 'Vận tốc trung bình' : 'Vận tốc trung bình'}
          unit={speedUnit === 'mps' ? 'm/s' : 'km/h'}
          color="#0F766E"
          digits={1}
          points={series.map((s) => ({
            x: s.simS,
            y: s.avgSpeedKmh != null ? (speedUnit === 'mps' ? s.avgSpeedKmh / 3.6 : s.avgSpeedKmh) : null,
          }))}
        />
        <TimeSeriesChart
          title="Lưu lượng xuất phát (cửa sổ trượt 60 s)"
          unit="xe/giờ"
          color="#7C3AED"
          digits={0}
          points={series.map((s) => ({ x: s.simS, y: s.flowVph }))}
        />
        <TimeSeriesChart
          title="Số xe dừng (vận tốc < 0,1 m/s)"
          unit="xe"
          color="#B45309"
          digits={0}
          points={series.map((s) => ({ x: s.simS, y: s.haltingCount }))}
        />
      </div>

      <div className="cc-grid-2">
        <HorizontalBars
          title="Phân bố cảnh báo theo trạng thái ùn tắc"
          unit="cảnh báo"
          color="#D97706"
          items={byState.map(([st, cnt]) => ({ label: CONGESTION_VI[st] ?? st, value: cnt }))}
          emptyText="Không ghi nhận cảnh báo ùn tắc hoặc sự cố trong mẫu mới nhất."
        />
        <div className="cc-card">
          <h3>Hành lang / Cụm có lưu lượng cao</h3>
          <div className="cc-table-wrap">
            <table className="cc-table">
              <thead>
                <tr><th>Hành lang</th><th>Số xe</th><th>Dừng</th><th>Hàng đợi (m)</th><th>Độ chiếm chỗ</th></tr>
              </thead>
              <tbody>
                {corridors.slice(0, 8).map((c) => (
                  <tr key={c.corridor_id}>
                    <td className="cc-mono">{c.corridor_id}</td>
                    <td>{fmtVal(c.vehicle_count, 0)}</td>
                    <td>{fmtVal(c.halting_count, 0)}</td>
                    <td>{fmtVal(c.total_queue_m, 1)}</td>
                    <td>{fmtVal(c.max_occupancy * 100, 1)}%</td>
                  </tr>
                ))}
                {corridors.length === 0 && (
                  <tr><td colSpan={5} className="muted">Chưa có dữ liệu hành lang từ bộ ước lượng giao thông.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="cc-card">
        <h3>Các đoạn đường (edge) nổi bật</h3>
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead>
              <tr><th>Edge ID</th><th>Hành lang</th><th>Số xe</th><th>Dừng</th><th>Vận tốc</th><th>Hàng đợi (m)</th><th>Độ chiếm chỗ</th></tr>
            </thead>
            <tbody>
              {hotEdges.map((e) => (
                <tr key={e.edge_id}>
                  <td className="cc-mono">{e.edge_id}</td>
                  <td className="cc-mono">{e.corridor_id}</td>
                  <td>{fmtVal(e.vehicle_count, 0)}</td>
                  <td>{fmtVal(e.halting_count, 0)}</td>
                  <td>{e.speed_mps != null ? fmtSpeed(e.speed_mps * 3.6, speedUnit) : '—'}</td>
                  <td>{fmtVal(e.queue_m, 1)}</td>
                  <td>{fmtVal(e.occupancy * 100, 1)}%</td>
                </tr>
              ))}
              {hotEdges.length === 0 && (
                <tr><td colSpan={7} className="muted">Chưa có mẫu đoạn đường hoạt động.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

import type { SignalStateV2, UavStateV2, VehiclePoseV2 } from '../../../../shared/contracts/session_v1';
import {
  mergeObservationPacket,
  type CameraMode,
  type SelectedObservationRecord,
  type Tuple3,
  type VirtualCamSelectedDevice,
} from '../../../../shared/camera/virtual_camera';
import { CameraWall, type WallLayout } from './camera_wall';

export interface CameraDeviceRow {
  device_id: string;
  device_type: string;
  legacy_subtype?: string;
  parent_station_id?: string | null;
  parent_device_id?: string | null;
  position_xyz_m?: number[];
  orientation_deg?: number[];
  geo?: number[];
  observation_capability?: { fov_h_deg?: number; range_m?: number; owner_uav_id?: string };
  connectivity_state?: string;
  operational_state?: string;
  timestamp_sim_ms?: number | null;
  provenance?: string;
  health?: { link_state?: string; hardware_state?: string; observation_state?: string; reason?: string };
}

/** Reusable camera card prepared for future virtual camera view integration. */
export function CameraSelectionCard({
  cam,
  obs,
  selected,
  onSelect,
}: {
  cam: CameraDeviceRow;
  obs?: Record<string, unknown>;
  selected: boolean;
  onSelect: () => void;
}) {
  const obsStatus = obs?.status ? String(obs.status) : 'UNAVAILABLE';
  const meas = (obs?.measurement ?? obs?.aggregate ?? {}) as Record<string, unknown>;
  const count = typeof meas.vehicle_count === 'number' ? meas.vehicle_count : null;
  return (
    <div
      className={`cc-cam-card${selected ? ' selected' : ''}`}
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(); } }}
    >
      <div className="cc-cam-card-head">
        <strong className="cc-mono">{cam.device_id}</strong>
        <span className={`cc-pill ${obsStatus === 'AVAILABLE' ? 'ok' : 'warn'}`}>
          {obsStatus === 'AVAILABLE' ? 'Có mẫu' : 'Không khả dụng'}
        </span>
      </div>
      <div className="cc-cam-kv">
        <span>Loại</span><span>{tDeviceType(cam.device_type)}</span>
        <span>Trạm / UAV</span><span className="cc-mono">{cam.parent_station_id ?? cam.parent_device_id ?? '—'}</span>
        <span>Trạng thái</span><span>{tStatus(cam.operational_state)}</span>
        <span>Sức khỏe</span><span>{tStatus(cam.health?.hardware_state ?? cam.connectivity_state)}</span>
        <span>Số xe quan sát</span><span>{count !== null ? `${count} xe (tổng hợp)` : '—'}</span>
      </div>
    </div>
  );
}

export function CamerasModule({
  devices,
  observations,
  gis,
  onFocusOnMap,
  overlayGeoById,
  vehicles,
  uavs,
  signals,
  connectionState,
  lastReceivedAtMs,
  runId,
  mapId,
  mapRevision,
  simulationMs,
}: {
  devices: CameraDeviceRow[];
  observations: Array<Record<string, unknown>>;
  gis: GisOverviewPayload | null;
  onFocusOnMap: (deviceId: string) => void;
  overlayGeoById?: Map<string, { geo: Tuple3; orientation_deg?: Tuple3; fov_h_deg?: number; range_m?: number; parent_device_id?: string | null; connectivity_state?: string }>;
  vehicles?: Map<string, VehiclePoseV2>;
  uavs?: Map<string, UavStateV2>;
  signals?: Map<string, SignalStateV2>;
  connectionState?: string;
  lastReceivedAtMs?: number | null;
  runId?: string | null;
  mapId?: string | null;
  mapRevision?: string | null;
  simulationMs?: number | null;
}) {
  const [filter, setFilter] = useState<'all' | 'FIXED_CAMERA' | 'UAV_CAMERA'>('all');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [camMode, setCamMode] = useState<CameraMode>('FIXED_CCTV');
  const [viewerOpen, setViewerOpen] = useState(true);
  const [viewMode, setViewMode] = useState<'single' | 'wall'>('single');
  const [wallLayout, setWallLayout] = useState<WallLayout>(4);

  // Clear stale camera selection when mapRevision changes
  useEffect(() => {
    setSelectedId(null);
    setCamMode('FIXED_CCTV');
  }, [mapRevision]);

  // Merge runtime devices with READY-state GIS cameras so inventory is honest (never invent missing altitude!)
  const cams: CameraDeviceRow[] =
    devices.length > 0
      ? devices.filter((d) => d.device_type === 'FIXED_CAMERA' || d.device_type === 'UAV_CAMERA')
      : (gis?.devices ?? [])
          .filter((d) => d.device_type.includes('CAMERA') || d.legacy_subtype.includes('CAMERA'))
          .map((d) => ({
            device_id: d.device_id,
            device_type: d.device_type === 'CCTV_CAMERA' ? 'FIXED_CAMERA' : d.device_type,
            legacy_subtype: d.legacy_subtype,
            parent_station_id: d.station_id,
            operational_state: d.operational_state,
            provenance: d.provenance,
            position_xyz_m: undefined,
            geo: undefined,
          }));

  const filtered = cams.filter((c) => filter === 'all' || c.device_type === filter);
  const obsCache = new Map<string, SelectedObservationRecord>();
  for (const o of observations) {
    mergeObservationPacket(obsCache, o, runId ?? null, mapRevision ?? null);
  }
  const obsById = new Map<string, Record<string, unknown>>();
  for (const [did, rec] of obsCache) obsById.set(did, rec.raw);
  const activeCam = filtered.find((c) => c.device_id === selectedId) ?? filtered[0] ?? null;
  const activeObs = activeCam ? obsById.get(activeCam.device_id) : undefined;
  const effectiveMode: CameraMode = activeCam?.device_type === 'UAV_CAMERA'
    ? (camMode === 'FIXED_CCTV' ? 'UAV_FPV' : camMode)
    : 'FIXED_CCTV';

  const allWallDevices: VirtualCamSelectedDevice[] = cams.map((c) => {
    const ov = overlayGeoById?.get(c.device_id);
    const hasOvGeo = Boolean(ov?.geo && ov.geo.length >= 3 && Number.isFinite(ov.geo[2]));
    const hasDevGeo = Boolean(c.geo && c.geo.length >= 3 && Number.isFinite(c.geo[2]));
    const geo: Tuple3 | null = hasOvGeo
      ? ov!.geo
      : hasDevGeo
        ? [c.geo![0], c.geo![1], c.geo![2]]
        : null;
    const ori: Tuple3 | null = ov?.orientation_deg
      ?? (c.orientation_deg && c.orientation_deg.length >= 2 ? [c.orientation_deg[0], c.orientation_deg[1], Number.isFinite(c.orientation_deg[2]) ? c.orientation_deg[2] : 0] : null);
    return {
      device_id: c.device_id,
      device_type: c.device_type,
      parent_station_id: c.parent_station_id,
      parent_device_id: ov?.parent_device_id ?? c.parent_device_id ?? c.observation_capability?.owner_uav_id ?? null,
      geo,
      orientation_deg: ori,
      fov_h_deg: ov?.fov_h_deg ?? c.observation_capability?.fov_h_deg,
      range_m: ov?.range_m ?? c.observation_capability?.range_m,
      connectivity_state: c.connectivity_state ?? ov?.connectivity_state ?? 'UNKNOWN',
      operational_state: c.operational_state,
      timestamp_sim_ms: typeof c.timestamp_sim_ms === 'number' ? c.timestamp_sim_ms : null,
      pose_source: geo && ori ? 'CONFIGURED' : 'UNAVAILABLE',
    };
  });

  const virtualCamDevice: VirtualCamSelectedDevice | null = activeCam
    ? (allWallDevices.find((d) => d.device_id === activeCam.device_id) ?? null)
    : null;

  return (
    <div className="cc-module-page" data-screen="cameras">
      <div className="cc-module-head">
        <div>
          <h2>Giám sát camera &amp; Nguồn quan sát</h2>
          <p>Dựng hình camera ảo đơn lẻ trực tiếp từ cảnh 3D và telemetry thực (FIXED_CCTV / UAV_FPV / UAV_NADIR). Không trộn lẫn với ground truth SUMO.</p>
        </div>
        <span className="cc-pill info">{cams.length} camera đăng ký</span>
      </div>

      <div className="cc-toolbar-row">
        <select value={filter} onChange={(e) => setFilter(e.target.value as 'all' | 'FIXED_CAMERA' | 'UAV_CAMERA')} aria-label="Lọc loại camera">
          <option value="all">Tất cả camera ({cams.length})</option>
          <option value="FIXED_CAMERA">Camera cố định ({cams.filter((c) => c.device_type === 'FIXED_CAMERA').length})</option>
          <option value="UAV_CAMERA">Camera trên UAV ({cams.filter((c) => c.device_type === 'UAV_CAMERA').length})</option>
        </select>
        {activeCam && (
          <button type="button" className="cc-btn-sm" onClick={() => setViewerOpen((v) => !v)}>
            <Icon name="camera" size={13} /> {viewerOpen ? 'Ẩn camera ảo 3D' : 'Mở camera ảo 3D'}
          </button>
        )}
        {activeCam && (
          <button type="button" className="cc-btn-sm" onClick={() => onFocusOnMap(activeCam.device_id)}>
            <Icon name="target" size={13} /> Xem trên bản đồ GIS
          </button>
        )}
        <button type="button" className={`cc-btn-sm${viewMode === 'single' ? ' active' : ''}`} onClick={() => { setViewMode('single'); setViewerOpen(true); }}>
          Camera đơn
        </button>
        <button type="button" className={`cc-btn-sm${viewMode === 'wall' && wallLayout === 1 ? ' active' : ''}`} onClick={() => { setViewMode('wall'); setWallLayout(1); }}>
          Wall 1
        </button>
        <button type="button" className={`cc-btn-sm${viewMode === 'wall' && wallLayout === 4 ? ' active' : ''}`} onClick={() => { setViewMode('wall'); setWallLayout(4); }}>
          Wall 2×2
        </button>
        <button type="button" className={`cc-btn-sm${viewMode === 'wall' && wallLayout === 9 ? ' active' : ''}`} onClick={() => { setViewMode('wall'); setWallLayout(9); }}>
          Wall 3×3
        </button>
      </div>

      {(viewMode === 'wall' || (viewMode === 'single' && viewerOpen)) && allWallDevices.length > 0 && (
        <CameraWall
          devices={allWallDevices}
          layout={viewMode === 'single' ? 1 : wallLayout}
          onLayoutChange={(l) => { setViewMode(l === 1 ? 'single' : 'wall'); setWallLayout(l); }}
          vehicles={vehicles ?? new Map()}
          uavs={uavs ?? new Map()}
          signals={signals ?? new Map()}
          observations={observations}
          connectionState={connectionState}
          lastReceivedAtMs={lastReceivedAtMs}
          runId={runId ?? null}
          mapId={mapId ?? null}
          mapRevision={mapRevision ?? null}
          simulationMs={simulationMs ?? null}
          preferredCameraId={viewMode === 'single' ? virtualCamDevice?.device_id ?? null : null}
          preferredMode={viewMode === 'single' ? effectiveMode : null}
          showCoverageMinimap={viewMode === 'single'}
          onSelectForMap={onFocusOnMap}
        />
      )}

      <div className="cc-cam-grid" style={{ marginTop: 12 }}>
        {filtered.map((cam) => (
          <CameraSelectionCard
            key={cam.device_id}
            cam={cam}
            obs={obsById.get(cam.device_id)}
            selected={activeCam?.device_id === cam.device_id}
            onSelect={() => {
              setSelectedId(cam.device_id);
              setCamMode(cam.device_type === 'UAV_CAMERA' ? 'UAV_FPV' : 'FIXED_CCTV');
              setViewerOpen(true);
            }}
          />
        ))}
        {filtered.length === 0 && (
          <div className="cc-card"><p className="muted">Không có camera phù hợp bộ lọc hiện tại.</p></div>
        )}
      </div>

      {activeCam && (
        <div className="cc-card" style={{ marginTop: 12 }}>
          <h3>Chi tiết camera &amp; Nguồn gốc quan sát — <span className="cc-mono">{activeCam.device_id}</span></h3>
          <dl className="details">
            <div><dt>Nhóm thiết bị</dt><dd>{tDeviceType(activeCam.device_type)}</dd></div>
            <div><dt>Trạm / UAV chủ quản</dt><dd className="cc-mono">{activeCam.parent_station_id ?? activeCam.parent_device_id ?? '—'}</dd></div>
            <div><dt>Hướng (heading/pitch/roll)</dt><dd>{activeCam.orientation_deg ? activeCam.orientation_deg.map((v) => fmtVal(v, 1)).join('° / ') + '°' : '—'}</dd></div>
            <div><dt>Nguồn gốc thiết bị</dt><dd>{tProvenance(activeCam.provenance)}</dd></div>
            <div><dt>Loại dữ liệu quan sát</dt><dd>{String(activeObs?.source ?? activeObs?.observation_kind ?? 'UNAVAILABLE_OBSERVATION')}</dd></div>
            <div><dt>Thời điểm mẫu (sim)</dt><dd>{activeObs?.timestamp_sim_ms != null ? fmtDurationVi(Number(activeObs.timestamp_sim_ms) / 1000) : '—'}</dd></div>
            <div><dt>Độ tươi</dt><dd>{activeObs?.freshness_s != null ? `${fmtVal(Number(activeObs.freshness_s), 2)} s` : '—'}</dd></div>
            <div><dt>Ghi chú</dt><dd>Dữ liệu tổng hợp ẩn danh theo vùng FoV; không trả danh tính xe hay ground truth toàn mạng.</dd></div>
          </dl>
        </div>
      )}
    </div>
  );
}

export function OperationsModule({
  client,
  optimizerStatus,
  decisions,
  role,
  runId,
  mapRevision,
  sessionStatus,
  onRefresh,
}: {
  client: SessionClient;
  optimizerStatus: Record<string, unknown> | null;
  decisions: Array<Record<string, unknown>>;
  role: string | null;
  runId: string | null;
  mapRevision: string | null;
  sessionStatus: string;
  onRefresh: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: 'ok' | 'warn' | 'bad'; text: string } | null>(null);
  const [rejectReason, setRejectReason] = useState('operator_rejected');

  const isAdmin = role === 'ADMIN';
  const canOperate = role === 'OPERATOR' || role === 'ADMIN';
  const activeRun = sessionStatus === 'RUNNING' || sessionStatus === 'PAUSED';
  const mode = String(optimizerStatus?.mode ?? '');
  const fallbackActive = Boolean(optimizerStatus?.fallback_active);
  const counters = (optimizerStatus?.counters ?? {}) as Record<string, number>;
  const detections = (optimizerStatus?.detections ?? []) as Array<Record<string, unknown>>;
  const rejectedCandidates = (optimizerStatus?.rejected_candidates ?? []) as Array<Record<string, unknown>>;

  const pending = decisions.filter((d) => d.approval_state === 'PROPOSED');
  const executed = decisions.filter((d) => d.execution_result === 'EXECUTED');
  const rejectedOrExpired = decisions.filter(
    (d) => d.execution_result === 'REJECTED' || d.approval_state === 'REJECTED' || d.approval_state === 'EXPIRED' || d.execution_result === 'FAILED',
  );

  const identityHeaders = (): Record<string, string> => {
    const h: Record<string, string> = {};
    if (runId) h['X-Reflux-Expected-Run-Id'] = runId;
    if (mapRevision) h['X-Reflux-Expected-Map-Revision'] = mapRevision;
    return h;
  };

  const changeMode = async (nextMode: string) => {
    setBusy(true);
    setMsg(null);
    try {
      const res = await client.requestJson<Record<string, unknown>>('/api/v1/optimizer/mode', {
        method: 'POST',
        expectedRunId: runId,
        headers: identityHeaders(),
        body: JSON.stringify({ mode: nextMode }),
      });
      setMsg({ tone: 'ok', text: `Đã cập nhật chế độ điều phối sang: ${OPTIMIZER_MODE_LABELS['vi-VN'][String(res.mode ?? nextMode)]?.label ?? nextMode}.` });
      onRefresh();
    } catch (err) {
      setMsg({ tone: 'bad', text: fmtErrorVi(err) });
    } finally {
      setBusy(false);
    }
  };

  const actDecision = async (decisionId: string, action: 'approve' | 'reject') => {
    setBusy(true);
    setMsg(null);
    try {
      const res = await client.requestJson<Record<string, unknown>>(`/api/v1/optimizer/decisions/${encodeURIComponent(decisionId)}/${action}`, {
        method: 'POST',
        expectedRunId: runId,
        headers: identityHeaders(),
        body: action === 'reject' ? JSON.stringify({ reason: rejectReason || 'operator_rejected' }) : undefined,
      });
      const execState = String(res.execution_result ?? '');
      if (action === 'approve') {
        if (execState === 'EXECUTED') {
          setMsg({ tone: 'ok', text: `Đã phê duyệt và xác nhận thực thi ${decisionId} (readback thành công).` });
        } else {
          setMsg({ tone: 'warn', text: `Đã ghi nhận phê duyệt ${decisionId}, nhưng kết quả thực thi là: ${tStatus(execState || 'PENDING')}.` });
        }
      } else {
        setMsg({ tone: 'ok', text: `Đã từ chối đề xuất ${decisionId}.` });
      }
      onRefresh();
    } catch (err) {
      setMsg({ tone: 'bad', text: fmtErrorVi(err) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="cc-module-page" data-screen="operations">
      <div className="cc-module-head">
        <div>
          <h2>Điều hành &amp; Tối ưu giao thông</h2>
          <p>Kết nối trực tiếp bộ tối ưu, cổng thẩm quyền và readback thực thi backend. Phê duyệt không được báo thành công cho đến khi readback xác nhận.</p>
        </div>
        <button type="button" className="cc-btn-sm" onClick={onRefresh}>
          <Icon name="refresh" size={13} /> Làm mới
        </button>
      </div>

      {msg && <div className={`cc-notice ${msg.tone}`} role="status">{msg.text}</div>}
      {fallbackActive && (
        <div className="cc-notice bad">
          Cảnh báo Fallback đang kích hoạt: {String(optimizerStatus?.fallback_reason ?? 'UNKNOWN')}
        </div>
      )}

      <div className="cc-card">
        <div className="cc-chart-head">
          <h3>Chế độ bộ tối ưu</h3>
          <span className="cc-pill info">{OPTIMIZER_MODE_LABELS['vi-VN'][mode]?.label ?? (mode || 'Chưa khả dụng')}</span>
        </div>
        <div className="cc-mode-group">
          {OPTIMIZER_MODES.map((m) => (
            <button
              key={m}
              type="button"
              className={`cc-mode-btn${mode === m ? ' active' : ''}`}
              disabled={busy || !activeRun || !isAdmin}
              onClick={() => void changeMode(m)}
            >
              {OPTIMIZER_MODE_LABELS['vi-VN'][m]?.label ?? m}
            </button>
          ))}
        </div>
        <p className="muted" style={{ marginTop: 8, fontSize: 12.5 }}>
          {!activeRun
            ? 'Phiên mô phỏng chưa hoạt động.'
            : !isAdmin
              ? 'Đổi chế độ tối ưu yêu cầu quyền Quản trị viên (ADMIN) ở backend; vai trò hiện tại chỉ xem hoặc phê duyệt/từ chối đề xuất (nếu là OPERATOR).'
              : OPTIMIZER_MODE_LABELS['vi-VN'][mode]?.desc ?? ''}
        </p>
      </div>

      <div className="cc-grid-4">
        <div className="cc-kpi-card"><span>Đề xuất chờ duyệt</span><strong>{pending.length}</strong><small>MANUAL / pending</small></div>
        <div className="cc-kpi-card"><span>Đã thực thi (readback)</span><strong>{fmtVal(counters.executed ?? executed.length, 0)}</strong><small>tín hiệu &amp; định tuyến</small></div>
        <div className="cc-kpi-card"><span>Từ chối / Quá hạn</span><strong>{fmtVal((counters.rejections ?? 0) + (counters.expired ?? 0), 0)}</strong><small>bị chặn an toàn</small></div>
        <div className="cc-kpi-card"><span>Thực thi thất bại</span><strong>{fmtVal(counters.failed ?? 0, 0)}</strong><small>{fallbackActive ? 'fallback hoạt động' : 'ổn định'}</small></div>
      </div>

      <div className="cc-card">
        <div className="cc-chart-head">
          <h3>Đề xuất đang chờ phê duyệt ({pending.length})</h3>
          <input
            type="text"
            aria-label="Lý do từ chối"
            value={rejectReason}
            onChange={(e) => setRejectReason(e.target.value)}
            placeholder="Lý do khi từ chối…"
            style={{ minHeight: 28, padding: '2px 8px', border: '1px solid #CBD5E1', borderRadius: 6, fontSize: 12.5 }}
          />
        </div>
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead>
              <tr><th>Mã</th><th>Hành động</th><th>Đích</th><th>Lý do đề xuất</th><th>Hết hạn (s)</th><th>Thao tác</th></tr>
            </thead>
            <tbody>
              {pending.map((d) => {
                const did = String(d.decision_id ?? '');
                return (
                  <tr key={did}>
                    <td className="cc-mono">{did}</td>
                    <td>{String(d.action_type ?? '—')}</td>
                    <td className="cc-mono">{String(d.target ?? '—')}</td>
                    <td>{String(d.rationale ?? d.reason ?? '—')}</td>
                    <td className="cc-mono">{fmtVal(Number(d.expires_at_s ?? 0), 1)}</td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      <button type="button" className="cc-btn-sm primary" disabled={busy || !canOperate} onClick={() => void actDecision(did, 'approve')}>
                        Phê duyệt
                      </button>{' '}
                      <button type="button" className="cc-btn-sm danger" disabled={busy || !canOperate} onClick={() => void actDecision(did, 'reject')}>
                        Từ chối
                      </button>
                    </td>
                  </tr>
                );
              })}
              {pending.length === 0 && (
                <tr><td colSpan={6} className="muted">Chưa có đề xuất chờ phê duyệt.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="cc-grid-2">
        <div className="cc-card">
          <h3>Phát hiện ùn tắc &amp; sự cố ({detections.length})</h3>
          <div className="cc-table-wrap">
            <table className="cc-table">
              <thead><tr><th>Vị trí</th><th>Mức độ</th><th>Nguồn</th><th>Thời điểm (s)</th></tr></thead>
              <tbody>
                {detections.slice(0, 12).map((d, i) => (
                  <tr key={String(d.detection_id ?? i)}>
                    <td className="cc-mono">{String(d.location ?? d.edge_id ?? '—')}</td>
                    <td>{CONGESTION_VI[String(d.severity ?? d.state ?? '')] ?? String(d.severity ?? d.state ?? '—')}</td>
                    <td>{String(d.source ?? 'SUMO')}</td>
                    <td className="cc-mono">{fmtVal(Number(d.detected_at_s ?? d.simulation_s ?? 0), 1)}</td>
                  </tr>
                ))}
                {detections.length === 0 && <tr><td colSpan={4} className="muted">Không có phát hiện đang hoạt động.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>

        <div className="cc-card">
          <h3>Kết quả thực thi &amp; Readback ({executed.length})</h3>
          <div className="cc-table-wrap">
            <table className="cc-table">
              <thead><tr><th>Mã</th><th>Đích</th><th>Readback</th><th>Đánh giá sau</th></tr></thead>
              <tbody>
                {executed.slice(0, 12).map((d) => {
                  const rb = (d.readback ?? {}) as Record<string, unknown>;
                  const mo = (d.monitor_outcome ?? null) as Record<string, unknown> | null;
                  return (
                    <tr key={String(d.decision_id)}>
                      <td className="cc-mono">{String(d.decision_id)}</td>
                      <td className="cc-mono">{String(d.target ?? '—')}</td>
                      <td>{String(rb.code ?? 'OK')}</td>
                      <td>{mo ? `t=${fmtVal(Number(mo.evaluated_at_s ?? 0), 1)} s` : 'Đang theo dõi'}</td>
                    </tr>
                  );
                })}
                {executed.length === 0 && <tr><td colSpan={4} className="muted">Chưa có lệnh được thực thi trong phiên này.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="cc-card">
        <h3>Lệnh bị từ chối / Quá hạn / Không đạt an toàn ({rejectedOrExpired.length + rejectedCandidates.length})</h3>
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead><tr><th>Mã / Ứng viên</th><th>Đích</th><th>Trạng thái</th><th>Lý do</th></tr></thead>
            <tbody>
              {rejectedOrExpired.slice(0, 12).map((d) => {
                const rb = (d.readback ?? {}) as Record<string, unknown>;
                return (
                  <tr key={String(d.decision_id)}>
                    <td className="cc-mono">{String(d.decision_id)}</td>
                    <td className="cc-mono">{String(d.target ?? '—')}</td>
                    <td>{tStatus(String(d.approval_state ?? d.execution_result ?? ''))}</td>
                    <td>{String(rb.code ?? rb.reason ?? '—')}</td>
                  </tr>
                );
              })}
              {rejectedCandidates.slice(0, 8).map((c, i) => (
                <tr key={`cand-${i}`}>
                  <td className="cc-mono">{String(c.action_type ?? 'CANDIDATE')}</td>
                  <td className="cc-mono">{String(c.target ?? '—')}</td>
                  <td>Từ chối tiền kiểm</td>
                  <td>{String(c.reason ?? '—')}</td>
                </tr>
              ))}
              {rejectedOrExpired.length === 0 && rejectedCandidates.length === 0 && (
                <tr><td colSpan={4} className="muted">Chưa ghi nhận lệnh bị từ chối hoặc quá hạn.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
