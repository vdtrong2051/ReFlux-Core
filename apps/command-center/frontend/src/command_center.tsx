/**
 * OC-06E.2 — Operational Command Center (all 13 modules wired to authoritative ReFlux backend).
 * Preserves GD1-D2 shell, shared SessionClient (single WS v2 connection, auto-auth),
 * 2D Operational GIS, SVG-only icon system, and centralized Vietnamese localization.
 */

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { SessionClient } from '../../../../shared/ui/sessionClient';
import { Icon, type IconName } from '../../../../shared/ui/icons';
import {
  OPTIMIZER_MODE_LABELS,
  fmtActionSummaryVi,
  fmtDurationVi,
  tConn,
  tDeviceType,
  tProvenance,
  tRole,
  tStatus,
  tUavRole,
} from '../../../../shared/ui/i18n';
import {
  INITIAL_GIS_LAYERS,
  OverviewGis,
  type GisLayers,
  type GisOverviewPayload,
  type GisSelection,
} from './overview_gis';
import {
  fmtSpeed,
  fmtVal,
  type ClusterSummaryPayload,
  type ReconciliationPayload,
  type SeriesSample,
  type SpeedUnit,
  type TrafficAnalyticsPayload,
  type UnifiedAuditRow,
} from './cc_types';
import { AnalyticsModule, CamerasModule, OperationsModule, type CameraDeviceRow } from './cc_modules_traffic';
import { ClustersModule, InfrastructureModule, IocModule, StationsModule, UavsModule } from './cc_modules_infra';
import { AuditModule, EventsModule, ExperimentsModule, SettingsModule } from './cc_modules_ops';
import './style.css';
import './cc_ext.css';

const MAX_SERIES_SAMPLES = 180;

const NAV_MODULES: ReadonlyArray<{ id: string; label: string; icon: IconName }> = [
  { id: 'overview', label: 'Tổng quan', icon: 'workspace' },
  { id: 'analytics', label: 'Phân tích giao thông', icon: 'results' },
  { id: 'cameras', label: 'Giám sát camera', icon: 'camera' },
  { id: 'operations', label: 'Điều hành', icon: 'sliders' },
  { id: 'ioc', label: 'IOC', icon: 'shield' },
  { id: 'stations', label: 'Trạm gác', icon: 'infra' },
  { id: 'uavs', label: 'Đội UAV', icon: 'follow' },
  { id: 'clusters', label: 'Phân vùng', icon: 'layers' },
  { id: 'infrastructure', label: 'Hạ tầng', icon: 'maps' },
  { id: 'events', label: 'Sự kiện', icon: 'events' },
  { id: 'experiments', label: 'Thí nghiệm', icon: 'setup' },
  { id: 'audit', label: 'Nhật ký', icon: 'info' },
  { id: 'settings', label: 'Cài đặt', icon: 'panel' },
];

type NavId = (typeof NAV_MODULES)[number]['id'];

const LAYER_GROUPS: Array<{ id: string; label: string; items: Array<{ key: keyof GisLayers; label: string }> }> = [
  {
    id: 'traffic',
    label: 'Giao thông',
    items: [
      { key: 'vehicles', label: 'Phương tiện' },
      { key: 'signals', label: 'Đèn tín hiệu' },
    ],
  },
  {
    id: 'base',
    label: 'Bản đồ gốc',
    items: [
      { key: 'roads', label: 'Đường và làn' },
      { key: 'junctions', label: 'Nút giao' },
      { key: 'clusters', label: 'Phân vùng' },
    ],
  },
  {
    id: 'infra',
    label: 'Hạ tầng & Giám sát',
    items: [
      { key: 'stations', label: 'IOC & Trạm gác' },
      { key: 'cameras', label: 'Camera cố định' },
      { key: 'sensors', label: 'Cảm biến giao thông' },
      { key: 'vms', label: 'Biển VMS & Chỉ hướng' },
      { key: 'comms', label: 'Nút truyền thông' },
    ],
  },
  {
    id: 'uav',
    label: 'Đội UAV & Sự kiện',
    items: [
      { key: 'uavs', label: 'UAV chỉ huy & thành viên' },
      { key: 'docks', label: 'Trạm đỗ và sạc UAV' },
      { key: 'events', label: 'Tuyến ảnh hưởng sự kiện' },
    ],
  },
];

const VEH_TYPE_VI: Record<string, string> = {
  car: 'Ô tô con',
  passenger: 'Ô tô con',
  motorcycle: 'Xe máy',
  moped: 'Xe gắn máy',
  bus: 'Xe buýt',
  truck: 'Xe tải',
  delivery: 'Xe giao hàng',
};

const MAP_TITLES_VI: Record<string, string> = {
  m01: 'Trục giao thông đô thị Ngã ba Huế',
  m02: 'Khu vực công trường Hòa Xuân',
  m03: 'Khu vực sự kiện sông Hàn',
  m04: 'Hành lang cao tốc Túy Loan',
};

function fmtNum(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return v.toLocaleString('vi-VN', { maximumFractionDigits: digits });
}

function signalCodeVi(code: string | undefined): string {
  if (!code) return 'Chưa có dữ liệu';
  if (code === 'G') return 'Xanh ưu tiên';
  if (code === 'g') return 'Xanh nhường đường';
  if (code === 'y' || code === 'Y') return 'Vàng';
  if (code === 'r') return 'Đỏ';
  return `Mã tín hiệu (${code})`;
}

function CommandCenterApp() {
  const client = useMemo(
    () =>
      new SessionClient({
        app: 'command',
        channels: ['session', 'traffic', 'signals', 'uavs', 'sensors', 'optimizer', 'coordination', 'events'],
        maxHz: 5,
      }),
    [],
  );
  const snap = useSyncExternalStore(client.subscribe, client.getSnapshot);

  const [nav, setNav] = useState<NavId>('overview');
  const [layers, setLayers] = useState<GisLayers>(INITIAL_GIS_LAYERS);
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({
    traffic: true,
    base: true,
    infra: true,
    uav: true,
  });
  const [selection, setSelection] = useState<GisSelection | null>(null);
  const [follow, setFollow] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [presentation, setPresentation] = useState(false);
  const [showEvents, setShowEvents] = useState(true);
  const [vehicleFilter, setVehicleFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [focusTrigger, setFocusTrigger] = useState(0);

  const [gis, setGis] = useState<GisOverviewPayload | null>(null);
  const [gisLoading, setGisLoading] = useState(false);
  const [gisError, setGisError] = useState<string | null>(null);
  const [speedUnit, setSpeedUnit] = useState<SpeedUnit>(() => {
    try {
      return localStorage.getItem('reflux_cc_speed_unit') === 'mps' ? 'mps' : 'kmh';
    } catch {
      return 'kmh';
    }
  });
  const [reconciliation, setReconciliation] = useState<ReconciliationPayload | null>(null);
  const [analytics, setAnalytics] = useState<TrafficAnalyticsPayload | null>(null);
  const [series, setSeries] = useState<SeriesSample[]>([]);
  const [optStatusFull, setOptStatusFull] = useState<Record<string, unknown> | null>(null);
  const [optDecisions, setOptDecisions] = useState<Array<Record<string, unknown>>>([]);
  const [infraDevices, setInfraDevices] = useState<Array<Record<string, unknown>>>([]);
  const [stationsList, setStationsList] = useState<Array<Record<string, unknown>>>([]);
  const [obsItems, setObsItems] = useState<Array<Record<string, unknown>>>([]);
  const [overlayGeoById, setOverlayGeoById] = useState<Map<string, { geo: [number, number, number]; orientation_deg?: [number, number, number]; fov_h_deg?: number; range_m?: number; parent_device_id?: string | null; connectivity_state?: string }>>(new Map());
  const [clusters, setClusters] = useState<ClusterSummaryPayload | null>(null);
  const [managedEvents, setManagedEvents] = useState<Record<string, unknown> | null>(null);
  const [evCapabilities, setEvCapabilities] = useState<Array<Record<string, unknown>>>([]);
  const [scenarios, setScenarios] = useState<Array<Record<string, unknown>>>([]);
  const [auditRows, setAuditRows] = useState<UnifiedAuditRow[]>([]);
  const [scenarioNotice, setScenarioNotice] = useState<Record<string, unknown> | null>(null);
  const loadedRevRef = useRef<string | null>(null);

  const handleSpeedUnitChange = (u: SpeedUnit) => {
    setSpeedUnit(u);
    try { localStorage.setItem('reflux_cc_speed_unit', u); } catch { /* ignore */ }
  };

  useEffect(() => {
    void client.start();
    return () => client.dispose();
  }, [client]);

  // Escape exits presentation mode
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPresentation(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const loadGisOverview = useCallback(async (expectedRev: string | null) => {
    setGisLoading(true);
    setGisError(null);
    try {
      const payload = await client.requestJson<GisOverviewPayload>('/api/v1/gis/overview', {
        signal: AbortSignal.timeout(30000),
      });
      // Reject delayed GIS response from a superseded map revision
      const activeRev = client.getSnapshot().mapRevision;
      if (activeRev && payload.native_revision && activeRev !== payload.native_revision && expectedRev && expectedRev !== activeRev) {
        return;
      }
      setGis(payload);
    } catch (err) {
      setGisError(String(err));
    } finally {
      setGisLoading(false);
    }
  }, [client]);

  // Fetch static GIS overview ONCE per mapRevision change (never on every telemetry tick!)
  useEffect(() => {
    if (!snap.auth) return;
    const rev = snap.mapRevision;
    if (!rev && loadedRevRef.current !== null) return;
    if (rev && loadedRevRef.current === rev) return;
    if (rev) loadedRevRef.current = rev;
    setSelection(null);
    setFollow(false);
    setInfraDevices([]);
    setObsItems([]);
    setOverlayGeoById(new Map());
    void loadGisOverview(rev);
  }, [snap.auth, snap.mapRevision, loadGisOverview]);

  // Clear vehicle/UAV selection and bounded time-series buffer on run_id change
  useEffect(() => {
    setSelection((prev) => (prev && (prev.kind === 'vehicle' || prev.kind === 'uav') ? null : prev));
    setFollow(false);
    setSeries([]);
    setAnalytics(null);
    setOptDecisions([]);
    setObsItems([]);
    setOverlayGeoById(new Map());
    setInfraDevices([]);
    setAuditRows([]);
  }, [snap.runId]);

  const moduleAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      moduleAbortRef.current?.abort();
    };
  }, []);

  const refreshModuleData = useCallback(async (targetNav: NavId) => {
    const cur = client.getSnapshot();
    if (!cur.auth || cur.connectionState !== 'connected') return;
    const st = String(cur.session?.status ?? '');
    if (st === 'SWITCHING' || st === 'INITIALIZING') return;
    moduleAbortRef.current?.abort();
    const ac = new AbortController();
    moduleAbortRef.current = ac;
    const gen = cur.runGeneration;
    const isCurrent = () => !ac.signal.aborted && client.getSnapshot().runGeneration === gen;
    const isExpectedAbort = (err: unknown) => {
      const s = String(err ?? '');
      return ac.signal.aborted || s.includes('AbortError') || s.includes('STALE_RESPONSE_DISCARDED') || s.includes('RUN_EXPIRED_LOCAL');
    };
    const runActive = st === 'RUNNING' || st === 'PAUSED';
    const opt = { signal: ac.signal, expectedRunId: cur.runId };

    if (targetNav === 'infrastructure' || targetNav === 'cameras' || targetNav === 'stations' || targetNav === 'uavs') {
      void client.requestJson<ReconciliationPayload>('/api/v1/infrastructure/reconciliation', opt).then((r) => { if (isCurrent()) setReconciliation(r); }).catch((e) => { if (!isExpectedAbort(e)) { /* preserve last valid state on transient error */ } });
      if (runActive) {
        void client.requestJson<{ items: Array<Record<string, unknown>> }>('/api/v1/infrastructure/devices?limit=500', opt).then((r) => { if (isCurrent()) setInfraDevices(r.items ?? []); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setInfraDevices([]); });
        void client.requestJson<Array<Record<string, unknown>>>('/api/v1/infrastructure/stations', opt).then((r) => { if (isCurrent()) setStationsList(Array.isArray(r) ? r : []); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setStationsList([]); });
      } else if (isCurrent()) {
        setInfraDevices([]);
        setStationsList([]);
      }
    }
    if (targetNav === 'cameras') {
      if (runActive) {
        void client.requestJson<{ items: Array<Record<string, unknown>> }>('/api/v1/infrastructure/observations?kind=FIXED_CAMERA&limit=200', opt).then((r) => { if (isCurrent()) setObsItems(r.items ?? []); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setObsItems([]); });
      } else if (isCurrent()) {
        setObsItems([]);
      }
      void client.requestJson<{ native_revision?: string; items: Array<Record<string, unknown>> }>('/api/v1/scene/overlay-devices?limit=800', opt).then((r) => {
        if (!isCurrent()) return;
        const activeRev = client.getSnapshot().mapRevision;
        if (r.native_revision && activeRev && r.native_revision !== activeRev) return;
        const m = new Map<string, { geo: [number, number, number]; orientation_deg?: [number, number, number]; fov_h_deg?: number; range_m?: number; parent_device_id?: string | null; connectivity_state?: string }>();
        for (const item of r.items ?? []) {
          const id = String(item.device_id ?? '');
          const g = item.geo as number[] | undefined;
          if (!id || !Array.isArray(g) || g.length < 3 || !Number.isFinite(Number(g[2]))) continue;
          const ori = item.orientation_deg as number[] | undefined;
          const cap = (item.observation_capability ?? {}) as Record<string, unknown>;
          const meta = (item.metadata ?? {}) as Record<string, unknown>;
          m.set(id, {
            geo: [Number(g[0]), Number(g[1]), Number(g[2])],
            orientation_deg: Array.isArray(ori) && ori.length >= 2 ? [Number(ori[0]), Number(ori[1]), Number(ori[2] ?? 0)] : undefined,
            fov_h_deg: typeof cap.fov_h_deg === 'number' ? cap.fov_h_deg : undefined,
            range_m: typeof cap.range_m === 'number' ? cap.range_m : undefined,
            parent_device_id: (item.parent_device_id as string | null | undefined) ?? (cap.owner_uav_id as string | undefined) ?? (meta.owner_uav_id as string | undefined) ?? null,
            connectivity_state: typeof item.connectivity_state === 'string' ? item.connectivity_state : undefined,
          });
        }
        setOverlayGeoById(m);
      }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setOverlayGeoById(new Map()); });
    }
    if (targetNav === 'analytics' || targetNav === 'overview') {
      void client.requestJson<TrafficAnalyticsPayload>('/api/v1/traffic/analytics', opt).then((r) => {
        if (!isCurrent()) return;
        setAnalytics(r);
        if (r.status === 'AVAILABLE') {
          setSeries((prev) => {
            if (prev.length > 0 && prev[prev.length - 1].simS === r.simulation_s) return prev;
            const next: SeriesSample[] = [
              ...prev,
              {
                simS: r.simulation_s,
                wallMs: r.wall_ms ?? Date.now(),
                activeVehicles: r.instantaneous?.active_vehicles ?? null,
                avgSpeedKmh: r.instantaneous?.avg_speed_kmh ?? null,
                flowVph: r.rolling_window?.flow_veh_per_h ?? null,
                haltingCount: r.instantaneous?.halting_count ?? null,
                queueM: r.instantaneous?.queue_m ?? null,
              },
            ];
            return next.length > MAX_SERIES_SAMPLES ? next.slice(next.length - MAX_SERIES_SAMPLES) : next;
          });
        }
      }).catch(() => {});
    }
    if (targetNav === 'operations' || targetNav === 'ioc') {
      void client.requestJson<Record<string, unknown>>('/api/v1/optimizer', opt).then((r) => { if (isCurrent()) setOptStatusFull(r); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setOptStatusFull(null); });
      if (runActive) {
        void client.requestJson<{ items: Array<Record<string, unknown>> }>('/api/v1/optimizer/decisions?limit=100', opt).then((r) => { if (isCurrent()) setOptDecisions(r.items ?? []); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setOptDecisions([]); });
      } else if (isCurrent()) {
        setOptDecisions([]);
      }
    }
    if (targetNav === 'ioc' || targetNav === 'stations' || targetNav === 'clusters') {
      void client.requestJson<ClusterSummaryPayload>('/api/v1/clusters/summary', opt).then((r) => { if (isCurrent()) setClusters(r); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setClusters(null); });
      if (runActive) {
        void client.requestJson<Array<Record<string, unknown>>>('/api/v1/infrastructure/stations', opt).then((r) => { if (isCurrent()) setStationsList(Array.isArray(r) ? r : []); }).catch(() => {});
      }
    }
    if (targetNav === 'audit') {
      void client.requestJson<{ items: UnifiedAuditRow[] }>('/api/v1/audit?limit=150', opt).then((r) => { if (isCurrent()) setAuditRows(r.items ?? []); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setAuditRows([]); });
    }
    if (targetNav === 'events' || targetNav === 'overview') {
      void client.requestJson<{ road_notice?: Record<string, unknown> | null }>('/api/v1/events/scenario', opt).then((r) => { if (isCurrent()) setScenarioNotice(r.road_notice ?? null); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setScenarioNotice(null); });
    }
    if (targetNav === 'events') {
      void client.requestJson<Record<string, unknown>>('/api/v1/events/managed', opt).then((r) => { if (isCurrent()) setManagedEvents(r); }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setManagedEvents(null); });
      void client.requestJson<{ categories: Record<string, Record<string, unknown>> | Array<Record<string, unknown>> }>('/api/v1/events/capabilities', { signal: ac.signal }).then((r) => {
        if (!isCurrent()) return;
        const cats = r.categories;
        if (Array.isArray(cats)) {
          setEvCapabilities(cats);
        } else if (cats && typeof cats === 'object') {
          setEvCapabilities(Object.entries(cats).map(([k, v]) => ({ category: k, ...(v || {}) })));
        } else {
          setEvCapabilities([]);
        }
      }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setEvCapabilities([]); });
    }
    if (targetNav === 'experiments') {
      void client.requestJson<{ builtins?: Array<Record<string, unknown>>; user?: Array<Record<string, unknown>>; items?: Array<Record<string, unknown>> }>('/api/v1/scenarios', { signal: ac.signal }).then((r) => {
        if (!isCurrent()) return;
        const merged = [...(r.builtins ?? []), ...(r.user ?? []), ...(r.items ?? [])];
        setScenarios(merged);
      }).catch((e) => { if (!isExpectedAbort(e) && isCurrent()) setScenarios([]); });
    }
  }, [client]);

  // Fetch reconciliation once per map revision so registry counts stay accurate in READY state
  useEffect(() => {
    if (!snap.auth || !snap.mapRevision || snap.connectionState !== 'connected') return;
    const ac = new AbortController();
    const gen = snap.runGeneration;
    void client.requestJson<ReconciliationPayload>('/api/v1/infrastructure/reconciliation', { signal: ac.signal, expectedRunId: snap.runId })
      .then((r) => { if (!ac.signal.aborted && client.getSnapshot().runGeneration === gen) setReconciliation(r); })
      .catch(() => {});
    return () => ac.abort();
  }, [snap.auth, snap.mapRevision, snap.runId, snap.runGeneration, snap.connectionState, client]);

  // Abort pending module requests during run/map transitions
  useEffect(() => {
    const st = String(snap.session?.status ?? '');
    if (st === 'SWITCHING' || st === 'INITIALIZING') {
      moduleAbortRef.current?.abort();
    }
  }, [snap.session?.status]);

  // Load module data on navigation / run / map change
  useEffect(() => {
    if (!snap.auth || snap.connectionState !== 'connected') return;
    void refreshModuleData(nav);
  }, [nav, snap.auth, snap.connectionState, snap.runId, snap.mapRevision, snap.runGeneration, refreshModuleData]);

  // Push live bounded time-series samples directly from WS V2 traffic_metrics (zero extra polling!)
  useEffect(() => {
    if (!snap.auth || snap.session?.status !== 'RUNNING') return;
    const tm = snap.observation?.traffic_metrics as Record<string, unknown> | undefined;
    if (!tm) return;
    const simS = (snap.session.simulation_ms ?? 0) / 1000;
    if (!Number.isFinite(simS) || simS <= 0) return;
    setSeries((prev) => {
      if (prev.length > 0 && simS - prev[prev.length - 1].simS < 0.8) return prev;
      const next: SeriesSample[] = [
        ...prev,
        {
          simS: Math.round(simS * 10) / 10,
          wallMs: Date.now(),
          activeVehicles: typeof tm.active_vehicles === 'number' ? tm.active_vehicles : null,
          avgSpeedKmh: typeof tm.avg_speed_kmh === 'number' ? tm.avg_speed_kmh : null,
          flowVph: typeof tm.flow_veh_per_h === 'number' ? tm.flow_veh_per_h : null,
          haltingCount: typeof tm.halting_count === 'number' ? tm.halting_count : null,
          queueM: typeof tm.queue_m === 'number' ? tm.queue_m : null,
        },
      ];
      return next.length > MAX_SERIES_SAMPLES ? next.slice(next.length - MAX_SERIES_SAMPLES) : next;
    });
  }, [snap.auth, snap.session?.status, snap.session?.simulation_ms, snap.observation]);

  // Gentle 2s refresh ONLY while viewing secondary live modules on a RUNNING simulation
  useEffect(() => {
    const status = snap.session?.status;
    if (!snap.auth || status !== 'RUNNING') return;
    if (!['overview', 'analytics', 'operations', 'cameras', 'ioc', 'audit', 'clusters'].includes(nav)) return;
    const t = window.setInterval(() => void refreshModuleData(nav), 2000);
    return () => window.clearInterval(t);
  }, [nav, snap.auth, snap.session?.status, refreshModuleData]);

  // Low-latency bounded, non-overlapping observation poll ONLY while Cameras view is active & RUNNING
  // (reduces delivery latency from 2000ms to ~300ms for all fixed cameras without extra WS connections).
  useEffect(() => {
    const status = snap.session?.status;
    if (nav !== 'cameras' || !snap.auth || status !== 'RUNNING' || snap.connectionState !== 'connected') return;
    let alive = true;
    let inFlight = false;
    let ac: AbortController | null = null;
    const pollObs = () => {
      if (!alive || inFlight) return;
      const cur = client.getSnapshot();
      if (!cur.auth || cur.connectionState !== 'connected' || String(cur.session?.status ?? '') !== 'RUNNING') return;
      const gen = cur.runGeneration;
      inFlight = true;
      ac = new AbortController();
      void client
        .requestJson<{ items: Array<Record<string, unknown>> }>('/api/v1/infrastructure/observations?kind=FIXED_CAMERA&limit=200', {
          signal: ac.signal,
          expectedRunId: cur.runId,
        })
        .then((r) => {
          if (alive && client.getSnapshot().runGeneration === gen) {
            setObsItems(r.items ?? []);
          }
        })
        .catch(() => { /* abort or transient conflict discarded */ })
        .finally(() => { inFlight = false; });
    };
    pollObs();
    const timer = window.setInterval(pollObs, 300);
    return () => {
      alive = false;
      window.clearInterval(timer);
      ac?.abort();
    };
  }, [nav, snap.auth, snap.session?.status, snap.connectionState, snap.runId, snap.mapRevision, client]);

  // Also merge live WS V2 'sensors' channel items when delivered on the existing WebSocket
  const mergedObsItems = useMemo(() => {
    const wsItems = Array.isArray((snap.sensors as { items?: unknown[] } | null)?.items)
      ? ((snap.sensors as { items: Array<Record<string, unknown>> }).items)
      : [];
    return wsItems.length ? [...wsItems, ...obsItems] : obsItems;
  }, [snap.sensors, obsItems]);

  const liveFresh = snap.connectionState === 'connected' && !snap.stale;
  const sessionStatus = snap.session?.status ?? 'LOADING';
  const mapKey = (gis?.map_key ?? snap.session?.map_id ?? '').toLowerCase();
  const mapTitle = MAP_TITLES_VI[mapKey] ?? (mapKey ? mapKey.toUpperCase() : 'Chờ dữ liệu bản đồ');

  // Authoritative KPI metrics (strictly null/'—' when unavailable or stale!)
  const vehList = useMemo(() => (liveFresh ? Array.from(snap.vehicles.values()) : []), [liveFresh, snap.vehicles]);
  const avgSpeedKmh = useMemo(() => {
    if (!liveFresh || sessionStatus === 'READY' || vehList.length === 0) return null;
    const sum = vehList.reduce((acc, v) => acc + (Number.isFinite(v.speed_mps) ? v.speed_mps : 0), 0);
    return (sum / vehList.length) * 3.6;
  }, [liveFresh, sessionStatus, vehList]);

  const vehByClass = useMemo(() => {
    const counts = new Map<string, number>();
    for (const v of vehList) counts.set(v.type_id, (counts.get(v.type_id) ?? 0) + 1);
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  }, [vehList]);

  const opt = (snap.optimizer ?? (snap.observation?.optimizer as Record<string, unknown> | undefined) ?? optStatusFull) as Record<string, unknown> | undefined;
  const wsTrafficMetrics = (snap.observation?.traffic_metrics as Record<string, unknown> | undefined) ?? null;
  const trafficState = opt?.traffic_state as Record<string, unknown> | undefined;
  const haltingVal = typeof wsTrafficMetrics?.halting_count === 'number'
    ? wsTrafficMetrics.halting_count
    : (typeof trafficState?.halting_count === 'number' ? trafficState.halting_count : null);
  const waitingVal = typeof wsTrafficMetrics?.total_estimated_stopped_s === 'number'
    ? wsTrafficMetrics.total_estimated_stopped_s
    : (typeof trafficState?.total_waiting_s === 'number' ? trafficState.total_waiting_s : null);
  const optMode = opt?.mode ? String(opt.mode) : null;

  const uavLiveList = useMemo(() => Array.from(snap.uavs.values()), [snap.uavs]);
  const configuredUavCount = useMemo(
    () => (gis?.devices ?? []).filter((d) => `${d.device_type} ${d.legacy_subtype}`.toUpperCase().includes('UAV')).length,
    [gis],
  );
  const activeUavCount = uavLiveList.filter((u) => ['TAKEOFF', 'TRANSIT', 'ON_MISSION', 'RETURNING', 'LANDING'].includes(u.state)).length;
  const signalCountDisplay = liveFresh && snap.signals.size > 0 ? snap.signals.size : (gis?.signal_controllers.length ?? null);
  const registryTotalDisplay = reconciliation?.counts.oc05_registry_total ?? gis?.devices.length ?? null;

  const roadNotice = (snap.observation?.road_notice as Record<string, unknown> | undefined) ?? scenarioNotice;
  const eventPhase = roadNotice?.phase ? String(roadNotice.phase) : (gis?.event_arm === 'event' ? 'WAITING' : null);

  // Run-scoped reliable events
  const currentRunEvents = useMemo(() => {
    const cur = snap.runId;
    return snap.reliableEvents
      .filter((e) => {
        const er = (e.payload as Record<string, unknown>)?.session
          ? ((e.payload as Record<string, unknown>).session as Record<string, unknown>)?.run_id
          : (e.payload as Record<string, unknown>)?.run_id ?? null;
        return !cur || !er || er === cur;
      })
      .slice()
      .reverse();
  }, [snap.reliableEvents, snap.runId]);

  // Search across static GIS objects + live vehicles/UAVs
  const searchMatches = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return [];
    const out: Array<{ label: string; sub: string; sel: GisSelection }> = [];
    for (const d of gis?.devices ?? []) {
      if (d.device_id.toLowerCase().includes(q) || d.display_name.toLowerCase().includes(q)) {
        out.push({ label: d.display_name || d.device_id, sub: tDeviceType(d.device_type), sel: { kind: 'device', id: d.device_id } });
        if (out.length >= 25) return out;
      }
    }
    for (const c of gis?.signal_controllers ?? []) {
      if (c.tls_id.toLowerCase().includes(q)) {
        out.push({ label: c.tls_id, sub: 'Bộ điều khiển đèn', sel: { kind: 'signal', id: c.tls_id } });
        if (out.length >= 25) return out;
      }
    }
    for (const j of gis?.junctions ?? []) {
      if (j[0].toLowerCase().includes(q)) {
        out.push({ label: j[0], sub: 'Nút giao', sel: { kind: 'junction', id: j[0] } });
        if (out.length >= 25) return out;
      }
    }
    if (liveFresh) {
      for (const u of snap.uavs.values()) {
        if (u.uav_id.toLowerCase().includes(q)) {
          out.push({ label: u.uav_id, sub: tUavRole(String(u.role)), sel: { kind: 'uav', id: u.uav_id } });
          if (out.length >= 25) return out;
        }
      }
      for (const v of snap.vehicles.values()) {
        if (v.vehicle_id.toLowerCase().includes(q)) {
          out.push({ label: v.vehicle_id, sub: VEH_TYPE_VI[v.type_id] ?? v.type_id, sel: { kind: 'vehicle', id: v.vehicle_id } });
          if (out.length >= 25) return out;
        }
      }
    }
    return out;
  }, [search, gis, liveFresh, snap.uavs, snap.vehicles]);

  // Verification hook for automated smoke checks (read-only state + safe view controls)
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__refluxCommand = {
      getClient: () => client,
      setNav: (id: NavId) => {
        setNav(id);
        if (id !== 'overview') { setSelection(null); setFollow(false); }
      },
      selectFirstDevice: () => {
        const d = gis?.devices?.[0];
        if (!d) return false;
        setSelection({ kind: 'device', id: d.device_id });
        setInspectorOpen(true);
        setFocusTrigger((x) => x + 1);
        return true;
      },
      selectFirstVehicle: () => {
        const v = vehList[0];
        if (!v) return false;
        setSelection({ kind: 'vehicle', id: v.vehicle_id });
        setInspectorOpen(true);
        setFocusTrigger((x) => x + 1);
        return true;
      },
      selectFirstSignal: () => {
        const c = gis?.signal_controllers?.[0];
        if (!c) return false;
        setSelection({ kind: 'signal', id: c.tls_id });
        setInspectorOpen(true);
        setFocusTrigger((x) => x + 1);
        return true;
      },
      getState: () => ({
        nav,
        role: snap.auth?.role ?? null,
        connectionState: snap.connectionState,
        sessionStatus,
        runId: snap.runId,
        mapKey: gis?.map_key ?? null,
        mapRevision: snap.mapRevision,
        simulationMs: snap.session?.simulation_ms ?? 0,
        vehicles: vehList.length,
        signalsLive: snap.signals.size,
        signalControllers: gis?.signal_controllers.length ?? 0,
        gisLines: gis?.lines.length ?? 0,
        gisJunctions: gis?.junctions.length ?? 0,
        gisDevices: gis?.devices.length ?? 0,
        registryTotal: registryTotalDisplay,
        uavsLive: snap.uavs.size,
        seriesSamples: series.length,
        discardedStale: snap.discardedStale,
        gisError,
      }),
    };
  }, [nav, snap, sessionStatus, gis, vehList, gisError, registryTotalDisplay, series.length]);

  const selectObject = (s: GisSelection | null) => {
    setSelection(s);
    setFollow(false);
    if (s) setInspectorOpen(true);
  };

  const statusTone =
    snap.connectionState === 'connected'
      ? 'good'
      : snap.connectionState === 'stale' || snap.connectionState === 'loading'
        ? 'warn'
        : 'bad';

  const renderInspectorContent = () => {
    if (!selection) {
      return (
        <div className="empty">
          <strong>Chưa chọn đối tượng</strong>
          <p>Nhấn vào phương tiện, đèn tín hiệu, UAV, trạm gác hoặc dùng ô tìm kiếm trên bản đồ để xem chi tiết.</p>
        </div>
      );
    }
    let title = '';
    let rows: Array<[string, string]> = [];
    let followable = false;

    if (selection.kind === 'vehicle') {
      const v = liveFresh ? snap.vehicles.get(selection.id) : undefined;
      if (v) {
        title = `${VEH_TYPE_VI[v.type_id] ?? v.type_id} ${v.vehicle_id}`;
        followable = true;
        rows = [
          ['Mã phương tiện', v.vehicle_id],
          ['Loại xe', VEH_TYPE_VI[v.type_id] ?? v.type_id],
          ['Làn đường', v.lane_id],
          ['Vận tốc', fmtSpeed(v.speed_mps * 3.6, speedUnit)],
          ['Hướng', `${fmtNum(v.heading_deg, 0)}°`],
          ['Tọa độ', v.position ? `${v.position[1].toFixed(6)}, ${v.position[0].toFixed(6)}` : '—'],
          ['Nguồn', 'SUMO trực tiếp'],
        ];
      }
    } else if (selection.kind === 'uav') {
      const u = snap.uavs.get(selection.id);
      if (u) {
        title = u.uav_id;
        followable = true;
        rows = [
          ['Mã UAV', u.uav_id],
          ['Vai trò', tUavRole(String(u.role))],
          ['Trạng thái bay', tStatus(u.state)],
          ['Mức pin', `${fmtNum(Number(u.battery_pct ?? 0))}%`],
          ['Độ cao', u.position ? `${fmtNum(u.position[2])} m` : '—'],
          ['Trạm phụ trách', String(u.station_id ?? '—')],
          ['Nhiệm vụ', u.mission_id ? String(u.mission_id) : 'Chưa giao nhiệm vụ'],
        ];
      }
    } else if (selection.kind === 'signal') {
      const c = gis?.signal_controllers.find((x) => x.tls_id === selection.id);
      const liveSig = liveFresh ? snap.signals.get(selection.id) : undefined;
      if (c) {
        title = `Bộ điều khiển đèn ${c.tls_id}`;
        rows = [
          ['Mã TLS', c.tls_id],
          ['Số đầu đèn', String(c.heads)],
          ['Pha hiện tại', liveSig?.phase != null ? String(liveSig.phase) : '—'],
          ['Trạng thái chung', liveSig?.state ? signalCodeVi(liveSig.state[0]) : 'Chưa có dữ liệu trực tiếp'],
          ['Tọa độ', `${c.lat.toFixed(6)}, ${c.lon.toFixed(6)}`],
          ['Nguồn', liveSig ? 'SUMO trực tiếp' : 'Cấu hình bản đồ gốc'],
        ];
      }
    } else if (selection.kind === 'junction') {
      const j = gis?.junctions.find((x) => x[0] === selection.id);
      if (j) {
        title = `Nút giao ${j[0]}`;
        rows = [
          ['Mã nút giao', j[0]],
          ['Loại nút', j[3] || '—'],
          ['Tọa độ', `${j[2].toFixed(6)}, ${j[1].toFixed(6)}`],
          ['Nguồn', 'Bản đồ gốc'],
        ];
      }
    } else if (selection.kind === 'device') {
      const d = gis?.devices.find((x) => x.device_id === selection.id);
      if (d) {
        title = d.display_name || d.device_id;
        rows = [
          ['Mã thiết bị', d.device_id],
          ['Nhóm thiết bị', tDeviceType(d.device_type)],
          ['Trạng thái', tStatus(d.operational_state)],
          ['Trạm / Cụm', String(d.station_id ?? d.cluster_id ?? '—')],
          ['Tọa độ', `${d.lat.toFixed(6)}, ${d.lon.toFixed(6)}`],
          ['Nguồn gốc', tProvenance(d.provenance)],
        ];
      }
    }

    if (!title) {
      return (
        <div className="empty">
          <strong>Đối tượng không còn khả dụng</strong>
          <p>Dữ liệu phiên đã thay đổi. Vui lòng chọn đối tượng khác trên bản đồ.</p>
        </div>
      );
    }

    return (
      <>
        <h3>{title}</h3>
        <dl className="details">
          {rows.map(([k, val]) => (
            <div key={k}><dt>{k}</dt><dd>{val}</dd></div>
          ))}
        </dl>
        <div className="actions">
          <button type="button" className="cc-icon-btn" onClick={() => setFocusTrigger((x) => x + 1)}>
            <Icon name="target" size={14} /> Đến vị trí
          </button>
          {followable && (
            <button type="button" className="cc-icon-btn" aria-pressed={follow} onClick={() => setFollow((f) => !f)}>
              <Icon name="follow" size={14} /> {follow ? 'Ngừng theo dõi' : 'Theo dõi'}
            </button>
          )}
        </div>
      </>
    );
  };

  const focusDeviceOnMap = (deviceId: string) => {
    setNav('overview');
    setSelection({ kind: 'device', id: deviceId });
    setInspectorOpen(true);
    setFocusTrigger((x) => x + 1);
  };

  const focusUavOnMap = (uavId: string) => {
    setNav('overview');
    setSelection({ kind: 'uav', id: uavId });
    setInspectorOpen(true);
    setFocusTrigger((x) => x + 1);
  };

  const renderNonOverviewModule = () => {
    if (nav === 'analytics') {
      return <AnalyticsModule analytics={analytics} series={series} speedUnit={speedUnit} sessionStatus={sessionStatus} />;
    }
    if (nav === 'cameras') {
      return (
        <CamerasModule
          devices={infraDevices as unknown as CameraDeviceRow[]}
          observations={mergedObsItems}
          gis={gis}
          onFocusOnMap={focusDeviceOnMap}
          overlayGeoById={overlayGeoById}
          vehicles={snap.vehicles}
          uavs={snap.uavs}
          signals={snap.signals}
          connectionState={snap.connectionState}
          lastReceivedAtMs={snap.lastReceivedAtMs}
          runId={snap.runId}
          mapId={snap.session?.map_id ?? null}
          mapRevision={snap.mapRevision}
          simulationMs={snap.coherentSimMs ?? snap.session?.simulation_ms ?? null}
        />
      );
    }
    if (nav === 'operations') {
      return (
        <OperationsModule
          client={client}
          optimizerStatus={optStatusFull ?? opt ?? null}
          decisions={optDecisions}
          role={snap.auth?.role ?? null}
          runId={snap.runId}
          mapRevision={snap.mapRevision}
          sessionStatus={sessionStatus}
          onRefresh={() => void refreshModuleData('operations')}
        />
      );
    }
    if (nav === 'ioc') {
      return (
        <IocModule
          coordination={snap.coordination}
          stations={stationsList}
          clusters={clusters}
          optimizerStatus={optStatusFull ?? opt ?? null}
          gis={gis}
        />
      );
    }
    if (nav === 'stations') {
      return (
        <StationsModule
          stations={stationsList}
          coordination={snap.coordination}
          clusters={clusters}
          gis={gis}
          devices={infraDevices}
        />
      );
    }
    if (nav === 'clusters') {
      return <ClustersModule clusters={clusters} />;
    }
    if (nav === 'uavs') {
      return (
        <UavsModule
          client={client}
          uavs={uavLiveList}
          gis={gis}
          stations={stationsList}
          role={snap.auth?.role ?? null}
          runId={snap.runId}
          mapRevision={snap.mapRevision}
          sessionStatus={sessionStatus}
          onFocusOnMap={focusUavOnMap}
          onRefresh={() => void refreshModuleData('uavs')}
        />
      );
    }
    if (nav === 'infrastructure') {
      return (
        <InfrastructureModule
          client={client}
          reconciliation={reconciliation}
          devices={infraDevices}
          gis={gis}
          role={snap.auth?.role ?? null}
          runId={snap.runId}
          mapRevision={snap.mapRevision}
          sessionStatus={sessionStatus}
          onRefresh={() => void refreshModuleData('infrastructure')}
        />
      );
    }
    if (nav === 'events') {
      return (
        <EventsModule
          client={client}
          gis={gis}
          eventPhase={eventPhase}
          managedEvents={managedEvents}
          capabilities={evCapabilities}
          currentRunEvents={currentRunEvents}
          role={snap.auth?.role ?? null}
          runId={snap.runId}
          sessionStatus={sessionStatus}
          onRefresh={() => void refreshModuleData('events')}
        />
      );
    }
    if (nav === 'experiments') {
      return <ExperimentsModule snap={snap} gis={gis} scenarios={scenarios} optimizerMode={optMode} />;
    }
    if (nav === 'audit') {
      return <AuditModule rows={auditRows} onRefresh={() => void refreshModuleData('audit')} />;
    }
    return (
      <SettingsModule
        client={client}
        snap={snap}
        gis={gis}
        speedUnit={speedUnit}
        onSpeedUnitChange={handleSpeedUnitChange}
        onResetLayers={() => setLayers(INITIAL_GIS_LAYERS)}
      />
    );
  };

  const showRightInspector = nav === 'overview' && inspectorOpen && !presentation;

  return (
    <main className={`workspace${presentation ? ' presentation' : ''}${showRightInspector ? '' : ' no-inspector'}${showEvents ? '' : ' no-events'}`}>
      {/* Top Bar (58px GD1-D2) */}
      <header className="top">
        <div className="brand">
          <div className="cc-brand-mark" aria-hidden="true">
            <Icon name="workspace" size={22} />
          </div>
          <div>
            <strong>ReFlux</strong>
            <span>TRUNG TÂM ĐIỀU HÀNH</span>
          </div>
        </div>
        <div className="top-center">
          <span className={`status ${statusTone}`} data-testid="connection-state">
            <i />{tConn(snap.connectionState)}
          </span>
          <span className="source-label">
            {mapKey ? `${mapKey.toUpperCase()} · ${tStatus(sessionStatus)}` : tStatus(sessionStatus)}
            {snap.session ? ` · ${fmtDurationVi(snap.session.simulation_ms / 1000)}` : ''}
          </span>
          <span className="cc-pill info">{tRole(snap.auth?.role)}</span>
        </div>
        <div className="actions top-actions">
          <button type="button" className="cc-icon-btn" onClick={() => client.retry()} title="Kết nối lại WebSocket V2">
            <Icon name="refresh" size={14} /> Kết nối lại
          </button>
          {nav === 'overview' && (
            <button type="button" onClick={() => setInspectorOpen((x) => !x)} aria-pressed={inspectorOpen}>
              Thông tin
            </button>
          )}
          <button type="button" onClick={() => setPresentation((x) => !x)} aria-pressed={presentation}>
            {presentation ? 'Thoát trình diễn' : 'Trình diễn'}
          </button>
        </div>
      </header>

      {/* Authoritative 6-Card KPI Strip (never fake zeros when unavailable!) */}
      <section className="kpis" aria-label="Chỉ số trực tiếp">
        <div>
          <span>Phương tiện hoạt động</span>
          <strong data-testid="vehicle-count">{liveFresh && sessionStatus !== 'READY' ? fmtNum(vehList.length, 0) : '—'}</strong>
          <small>{liveFresh && sessionStatus !== 'READY' ? 'xe đang lưu thông' : 'chờ phiên chạy'}</small>
        </div>
        <div>
          <span>Vận tốc trung bình</span>
          <strong>{avgSpeedKmh !== null ? fmtVal(speedUnit === 'mps' ? avgSpeedKmh / 3.6 : avgSpeedKmh) : '—'}</strong>
          <small>{avgSpeedKmh !== null ? (speedUnit === 'mps' ? 'm/s' : 'km/h') : 'chưa có dữ liệu'}</small>
        </div>
        <div>
          <span>Xe dừng / Chờ</span>
          <strong>{haltingVal !== null ? fmtNum(haltingVal, 0) : '—'}</strong>
          <small>{waitingVal !== null ? `dừng ${fmtDurationVi(waitingVal)}` : 'chưa có dữ liệu'}</small>
        </div>
        <div>
          <span>Bộ điều khiển đèn</span>
          <strong>{signalCountDisplay !== null ? fmtNum(signalCountDisplay, 0) : '—'}</strong>
          <small>{liveFresh && snap.signals.size > 0 ? 'SUMO trực tiếp' : 'bản đồ gốc'}</small>
        </div>
        <div>
          <span>Đội UAV</span>
          <strong>{uavLiveList.length > 0 ? `${activeUavCount}/${uavLiveList.length}` : (gis ? fmtNum(configuredUavCount, 0) : '—')}</strong>
          <small>{uavLiveList.length > 0 ? 'đang bay / đăng ký' : 'đã cấu hình'}</small>
        </div>
        <div>
          <span>Hạ tầng vận hành</span>
          <strong>{registryTotalDisplay !== null ? fmtNum(registryTotalDisplay, 0) : '—'}</strong>
          <small>{reconciliation ? `kịch bản: ${reconciliation.counts.scenario_devices}` : 'thiết bị đăng ký'}</small>
        </div>
      </section>

      {/* Left Navigation (13 Modules) + Grouped GIS Layer Controls */}
      <aside className="sidebar">
        <div className="eyebrow">KHÔNG GIAN LÀM VIỆC</div>
        <nav aria-label="Điều hướng Trung tâm điều hành">
          {NAV_MODULES.map((m) => (
            <button
              key={m.id}
              type="button"
              data-cc-nav={m.id}
              className={`cc-nav-btn${nav === m.id ? ' active' : ''}`}
              aria-current={nav === m.id ? 'page' : undefined}
              onClick={() => {
                setNav(m.id);
                if (m.id !== 'overview') {
                  setSelection(null);
                  setFollow(false);
                }
              }}
            >
              <Icon name={m.icon} size={15} />
              <span>{m.label}</span>
            </button>
          ))}
        </nav>

        {nav === 'overview' && (
          <>
            <div className="divider" />
            <div className="eyebrow">LỚP BẢN ĐỒ GIS</div>
            {LAYER_GROUPS.map((grp) => {
              const open = expandedGroups[grp.id] ?? true;
              return (
                <div key={grp.id} className="cc-layer-group">
                  <button
                    type="button"
                    className="cc-layer-toggle"
                    onClick={() => setExpandedGroups((prev) => ({ ...prev, [grp.id]: !open }))}
                  >
                    <span>{grp.label}</span>
                    <Icon name={open ? 'chevronDown' : 'chevronRight'} size={13} />
                  </button>
                  {open && grp.items.map((it) => (
                    <label className="check" key={it.key}>
                      <input
                        type="checkbox"
                        checked={layers[it.key]}
                        onChange={(e) => setLayers((prev) => ({ ...prev, [it.key]: e.target.checked }))}
                      />
                      <span>{it.label}</span>
                    </label>
                  ))}
                </div>
              );
            })}
          </>
        )}
      </aside>

      {/* Center Workspace */}
      <section className="center">
        {(gisError || snap.error || snap.connectionState === 'stale' || snap.connectionState === 'disconnected') && (
          <div className="cc-stale-banner" role="status">
            <span>
              {gisError
                ? `Lỗi nạp bản đồ GIS: ${gisError}`
                : snap.error
                  ? `Lỗi kết nối: ${snap.error}`
                  : snap.connectionState === 'disconnected'
                    ? 'Mất kết nối máy chủ — đang tự động kết nối lại…'
                    : 'Dữ liệu trễ quá 3 giây — tạm ẩn trạng thái phương tiện động.'}
            </span>
            <button type="button" onClick={() => { client.retry(); if (gisError) void loadGisOverview(snap.mapRevision); }}>
              Thử lại
            </button>
          </div>
        )}

        {nav === 'overview' ? (
          <>
            <div className="map-header">
              <div>
                <h1>{mapTitle}</h1>
                <p>
                  {gis ? `${gis.map_key.toUpperCase()} · ${gis.profile ?? 'Thăm dò cơ bản'}` : 'Chờ thông tin khu vực mô phỏng'}
                  {optMode && <span> · Điều phối: {OPTIMIZER_MODE_LABELS['vi-VN'][optMode]?.label ?? optMode}</span>}
                </p>
              </div>
              <div className="search">
                <input
                  aria-label="Tìm đối tượng trên bản đồ"
                  placeholder="Tìm thiết bị, nút giao, đèn, xe…"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
                {search && (
                  <div className="search-results" role="region" aria-label="Kết quả tìm kiếm">
                    {searchMatches.length > 0 ? searchMatches.map((item) => (
                      <button
                        key={`${item.sel.kind}:${item.sel.id}`}
                        type="button"
                        onClick={() => {
                          selectObject(item.sel);
                          setFocusTrigger((x) => x + 1);
                          setSearch('');
                        }}
                      >
                        <strong>{item.label}</strong> <small className="muted">· {item.sub}</small>
                      </button>
                    )) : <p className="muted">Không tìm thấy đối tượng phù hợp.</p>}
                  </div>
                )}
              </div>
              <select aria-label="Lọc phương tiện" value={vehicleFilter} onChange={(e) => setVehicleFilter(e.target.value)}>
                <option value="all">Tất cả xe</option>
                <option value="car">Ô tô con</option>
                <option value="motorcycle">Xe máy</option>
                <option value="bus">Xe buýt</option>
                <option value="truck">Xe tải</option>
              </select>
            </div>

            <OverviewGis
              gis={gis}
              vehicles={snap.vehicles}
              signals={snap.signals}
              uavs={snap.uavs}
              layers={layers}
              selection={selection}
              onSelect={selectObject}
              follow={follow}
              vehicleFilter={vehicleFilter}
              focusTrigger={focusTrigger}
              liveFresh={liveFresh}
              eventPhase={eventPhase}
              loading={gisLoading}
            />

            <div className="legend-strip">
              <span><i className="cc-legend-dot" style={{ background: '#2563EB' }} />Ô tô</span>
              <span><i className="cc-legend-dot" style={{ background: '#0F766E' }} />Xe máy</span>
              <span><i className="cc-legend-dot" style={{ background: '#B45309' }} />Xe tải</span>
              <span><i className="cc-legend-dot" style={{ background: '#7C3AED' }} />Xe buýt</span>
              <span><i className="cc-legend-sq" style={{ background: '#172B4D' }} />IOC / Trạm gác</span>
              <span><i className="cc-legend-dot" style={{ background: '#0284C7' }} />Camera</span>
              <span><i className="cc-legend-diamond" style={{ background: '#DC2626' }} />UAV chỉ huy</span>
              <span><i className="cc-legend-diamond" style={{ background: '#EA580C' }} />UAV thành viên</span>
              <span className="muted">Đèn: xanh / vàng / đỏ / xám</span>
            </div>
          </>
        ) : renderNonOverviewModule()}
      </section>

      {/* Right Contextual Inspector (Overview only!) */}
      {showRightInspector && (
        <aside className="inspector">
          <div className="panel-heading">
            <h2>Thông tin đối tượng</h2>
            <button type="button" aria-label="Đóng bảng thông tin" onClick={() => setInspectorOpen(false)}>
              <Icon name="close" size={14} />
            </button>
          </div>
          {renderInspectorContent()}
          {vehByClass.length > 0 && (
            <>
              <h3>Phân bố phương tiện</h3>
              {vehByClass.map(([cls, count]) => (
                <div className="bar-row" key={cls}>
                  <span>{VEH_TYPE_VI[cls] ?? cls}</span>
                  <strong>{count}</strong>
                  <div><i style={{ width: `${Math.round((100 * count) / Math.max(1, vehList.length))}%` }} /></div>
                </div>
              ))}
            </>
          )}
        </aside>
      )}

      {/* Collapsible Event Bar */}
      <section className="eventbar">
        <button type="button" onClick={() => setShowEvents((x) => !x)} aria-expanded={showEvents} className="cc-icon-btn">
          <Icon name={showEvents ? 'chevronDown' : 'chevronRight'} size={13} />
          Sự kiện gần nhất ({currentRunEvents.length})
        </button>
        {showEvents && (
          <div>
            {currentRunEvents.slice(0, 4).map((e, i) => (
              <span key={i}>
                <small>{new Date(e.at_ms).toLocaleTimeString('vi-VN')}</small>{' '}
                {fmtActionSummaryVi(e.event_kind, e.payload)}
              </span>
            ))}
            {currentRunEvents.length === 0 && <span className="muted">Chưa có sự kiện nào trong phiên hiện tại.</span>}
          </div>
        )}
      </section>

      {/* Footer Status Bar */}
      <footer>
        <span>Trạng thái: {tStatus(sessionStatus)}</span>
        <span>Chu kỳ: {snap.session ? fmtNum(snap.session.tick, 0) : '—'}</span>
        <span>Thời gian: {snap.session ? fmtDurationVi(snap.session.simulation_ms / 1000) : '—'}</span>
        <span>Độ trễ: {snap.latencyMs !== null ? `${snap.latencyMs} ms` : '—'}</span>
        <span>Gap / Resync: {snap.gaps} / {snap.resyncs}</span>
        <span className="footer-end">ReFlux · Trung tâm điều hành</span>
      </footer>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<CommandCenterApp />);
