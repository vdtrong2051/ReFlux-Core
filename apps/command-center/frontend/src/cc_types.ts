/**
 * Shared TypeScript types & helpers for OC-06E.2 Operational Command Center modules.
 */

export type SpeedUnit = 'kmh' | 'mps';

export interface SeriesSample {
  simS: number;
  wallMs: number;
  activeVehicles: number | null;
  avgSpeedKmh: number | null;
  flowVph: number | null;
  haltingCount: number | null;
  queueM: number | null;
}

export interface TrafficAnalyticsPayload {
  schema_version: number;
  status: string;
  reason?: string;
  run_id: string | null;
  map_revision?: string | null;
  tick?: number;
  simulation_s: number;
  wall_ms?: number;
  flow_window_s: number;
  effective_flow_window_s?: number | null;
  instantaneous?: {
    active_vehicles: number;
    avg_speed_kmh: number | null;
    halting_count: number;
    queue_m: number | null;
    total_estimated_stopped_s: number | null;
    mean_estimated_stopped_s: number | null;
  };
  cumulative?: {
    departed: number;
    arrived: number;
  };
  rolling_window?: {
    flow_veh_per_h: number | null;
    departures_in_window: number;
    window_s: number;
  };
  completed_trips?: {
    samples: number;
    mean_travel_time_s: number | null;
  };
  congestion_distribution?: {
    by_state: Record<string, number>;
    corridors: Array<{
      corridor_id: string;
      vehicle_count: number;
      halting_count: number;
      mean_speed_ratio: number | null;
      max_occupancy: number;
      total_queue_m: number;
      active_incidents: number;
      spillback_edges: string[];
    }>;
    hot_edges: Array<{
      edge_id: string;
      corridor_id: string;
      vehicle_count: number;
      speed_mps: number | null;
      speed_ratio: number | null;
      occupancy: number;
      halting_count: number;
      queue_m: number;
      downstream_congestion: number;
    }>;
  };
  detections?: Array<Record<string, unknown>>;
  active_event_impact?: {
    case?: string;
    phase?: string;
    affected_lanes: string[];
  } | null;
}

export interface ReconciliationPayload {
  schema_version: number;
  map_key: string;
  native_revision: string;
  source_of_truth: string;
  rules: Record<string, string>;
  counts: {
    scenario_devices: number;
    scenario_prebound_tls: number;
    native_tls_controllers: number;
    unbound_native_tls_added: number;
    derived_overlays_total: number;
    oc05_registry_total: number;
    studio_config_only_overlays: number;
  };
  derived_by_type: Record<string, number>;
  registry_by_type: Record<string, number>;
  registry_by_provenance: Record<string, number>;
  registry_by_state: Record<string, number>;
}

export interface ClusterSummaryPayload {
  schema_version: number;
  status: string;
  reason?: string;
  run_id?: string | null;
  has_authoritative_polygons: boolean;
  geometry_source: string;
  clusters_total?: number;
  clusters: Array<{
    cluster_id: string;
    kind: string;
    edge_count: number;
    sample_edges: string[];
    tls_count: number;
    sample_tls: string[];
    adjacent_clusters: string[];
    responsible_stations: string[];
    traffic?: {
      vehicle_count: number;
      halting_count: number;
      max_occupancy: number;
      total_queue_m: number;
      active_incidents: number;
    } | null;
    geometry_source: string;
  }>;
  station_mappings: Array<{
    cluster_id: string;
    station_id: string;
    service_lane_count?: number;
    source?: string;
  }>;
}

export interface UnifiedAuditRow {
  source: string;
  category?: string;
  severity?: string;
  id?: string;
  run_id?: string | null;
  at_s?: number | null;
  wall_ms?: number | null;
  actor?: string | null;
  action?: string | null;
  target?: string | null;
  status?: string | null;
  approval?: string | null;
  detail?: Record<string, unknown>;
}

export function fmtVal(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return v.toLocaleString('vi-VN', { maximumFractionDigits: digits });
}

export function fmtSpeed(kmh: number | null | undefined, unit: SpeedUnit): string {
  if (kmh == null || !Number.isFinite(kmh)) return '—';
  if (unit === 'mps') return `${fmtVal(kmh / 3.6, 1)} m/s`;
  return `${fmtVal(kmh, 1)} km/h`;
}

export function fmtErrorVi(err: unknown): string {
  const s = String(err ?? '');
  if (s.includes('ADMIN_REQUIRED')) return 'Thao tác này yêu cầu quyền Quản trị viên (ADMIN).';
  if (s.includes('OPERATOR_REQUIRED')) return 'Thao tác này yêu cầu quyền Người vận hành (OPERATOR) trở lên.';
  if (s.includes('RUN_EXPIRED')) return 'Lệnh bị từ chối vì phiên mô phỏng đã thay đổi (Run ID cũ).';
  if (s.includes('MAP_REVISION_MISMATCH')) return 'Lệnh bị từ chối vì bản đồ hiện hành đã thay đổi.';
  if (s.includes('DECISION_EXPIRED')) return 'Đề xuất đã quá hạn hiệu lực và không được thực thi.';
  if (s.includes('OBSERVE_MODE_READ_ONLY')) return 'Bộ tối ưu đang ở chế độ Chỉ quan sát, không thể phê duyệt thực thi.';
  if (s.includes('NO_ACTIVE_OPTIMIZER')) return 'Phiên mô phỏng chưa chạy nên bộ tối ưu chưa khả dụng.';
  if (s.includes('NO_ACTIVE_INFRASTRUCTURE')) return 'Phiên mô phỏng chưa chạy nên hạ tầng động chưa khả dụng.';
  if (s.includes('UNSUPPORTED_LOCATION')) return 'Vị trí không gắn bộ điều khiển đèn native (bị từ chối để bảo vệ bản đồ).';
  if (s.includes('DUPLICATE_OR_ALREADY_APPROVED')) return 'Đề xuất này đã được phê duyệt hoặc thực thi trước đó.';
  return s.replace(/^Error:\s*/, '').slice(0, 180);
}
