export type ScreenId = 'maps' | 'setup' | 'workspace' | 'events' | 'infra' | 'results';

export interface CatalogProfile {
  id: string;
  kind: 'demand' | 'event_arm';
  label: string;
  case?: string;
  arm?: string;
  seed?: number | null;
  vehicles?: number | null;
}

export interface CatalogEventPlan {
  case: string;
  seed?: number | null;
  step_ms?: number | null;
  activate_s?: number | null;
  restore_s?: number | null;
  teleport_wait_s?: number | null;
  affected_lanes: string[];
  full_closed_edges?: string[];
  actions_count?: number;
}

export interface CuratedPreset {
  preset_id: string;
  camera_id: string;
  label: string;
  kind: 'operational' | 'event' | 'corridor' | 'junction' | 'street' | 'overview';
  focus: [number, number, number];
  eye?: [number, number, number] | null;
  heading: number;
  pitch: number;
  range: number;
  overview: boolean;
}

export interface CatalogMapItem {
  map_key: string;
  map_id: string;
  slug: string;
  title: string;
  description: string;
  native_revision: string;
  network_sha256: string;
  geometry_sha256: string;
  scene_revision: string;
  scene_sha256: string;
  scene_available: boolean;
  runtime_available: boolean;
  has_coordination: boolean;
  preview_url?: string;
  bounds: [number, number, number, number] | null;
  cameras_count: number;
  signal_heads_count: number;
  signal_controllers_count: number;
  tls_count: number;
  device_count: number;
  presets: CuratedPreset[];
  profiles: CatalogProfile[];
  events: CatalogEventPlan[];
  visual_status?: string;
}

export interface OverlayDevice {
  device_id: string;
  device_type: string;
  display_name?: string;
  station_id?: string | null;
  cluster_id?: string | null;
  operational_state?: string;
  health_state?: string;
  connectivity_state?: string;
  source_provenance?: string;
  asset_id?: string | null;
  asset_status?: string | null;
  native_tls_id?: string | null;
  role?: string | null;
  mission_state?: string | null;
  mission_id?: string | null;
  battery_pct?: number | null;
  geo?: [number, number, number];
  position_xyz_m?: number[];
  [key: string]: unknown;
}

export interface ScenarioInfo {
  map_key: string;
  profile: string | null;
  event_arm: string | null;
  event_plan: Record<string, unknown> | null;
  road_notice: Record<string, unknown> | null;
  seed: number;
  step_ms: number;
  scope?: string;
}

export interface AuditItem {
  source: 'optimizer' | 'infrastructure';
  id: string;
  at_s: number;
  action: string;
  target: string;
  status: string;
  approval: string;
  detail?: Record<string, unknown>;
}

export interface SelectedEntity {
  category: string;
  id: string;
  label: string;
  fields: Array<{ key: string; value: string }>;
  raw?: Record<string, unknown>;
  followable?: boolean;
  geo?: [number, number, number];
}

export type LayerKey =
  | 'roads'
  | 'markings'
  | 'structures'
  | 'terrain'
  | 'buildings'
  | 'water'
  | 'green'
  | 'vehicles'
  | 'signals'
  | 'cameras'
  | 'sensors'
  | 'uavs'
  | 'stations'
  | 'vms'
  | 'comms';

export interface LayerGroupDef {
  id: string;
  label: string;
  layers: Array<{ key: LayerKey; label: string }>;
}

export const LAYER_GROUPS: LayerGroupDef[] = [
  {
    id: 'traffic',
    label: 'Giao thông',
    layers: [
      { key: 'vehicles', label: 'Phương tiện giao thông' },
      { key: 'roads', label: 'Mặt đường và nút giao' },
      { key: 'markings', label: 'Vạch kẻ đường' },
    ],
  },
  {
    id: 'terrain',
    label: 'Địa hình và công trình',
    layers: [
      { key: 'structures', label: 'Cầu và hầm' },
      { key: 'buildings', label: 'Công trình' },
      { key: 'terrain', label: 'Địa hình nền' },
      { key: 'water', label: 'Mặt nước' },
      { key: 'green', label: 'Cây xanh' },
    ],
  },
  {
    id: 'infra',
    label: 'Hạ tầng điều phối',
    layers: [
      { key: 'signals', label: 'Đèn tín hiệu' },
      { key: 'stations', label: 'Trạm gác và bãi đỗ UAV' },
      { key: 'vms', label: 'Biển báo VMS và chỉ hướng' },
      { key: 'comms', label: 'Nút truyền thông' },
    ],
  },
  {
    id: 'uav',
    label: 'UAV và vùng quan sát',
    layers: [
      { key: 'uavs', label: 'Đội UAV và đường bay' },
      { key: 'cameras', label: 'Camera cố định' },
      { key: 'sensors', label: 'Cảm biến giao thông' },
    ],
  },
];
