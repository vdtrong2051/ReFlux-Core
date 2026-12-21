import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { SessionClient } from '../../../../shared/ui/sessionClient';
import { LoadingProgress, StatusPill } from '../../../../shared/ui/components';
import { Icon, type IconName } from '../../../../shared/ui/icons';
import {
  OPTIMIZER_MODE_LABELS,
  tConn,
  tDeviceType,
  tProvenance,
  tRole,
  tStatus,
  tUavRole,
} from '../../../../shared/ui/i18n';
import { UrbanCesiumEngine, type EngineMetrics } from './cesium_engine';
import {
  InfrastructureInspectorScreen,
  MapSelectionScreen,
  ReplayResultsScreen,
} from './components/Screens';
import {
  EventManagerStudioScreen,
  ScenarioStudioScreen,
} from './components/StudioPanels';
import {
  LAYER_GROUPS,
  type AuditItem,
  type CatalogMapItem,
  type LayerKey,
  type OverlayDevice,
  type ScenarioInfo,
  type ScreenId,
  type SelectedEntity,
} from './types';

const NAV_ITEMS: Array<{ id: ScreenId; label: string; icon: IconName }> = [
  { id: 'maps', label: 'Chọn bản đồ', icon: 'maps' },
  { id: 'setup', label: 'Thiết lập kịch bản', icon: 'setup' },
  { id: 'workspace', label: 'Không gian 3D', icon: 'workspace' },
  { id: 'events', label: 'Sự kiện', icon: 'events' },
  { id: 'infra', label: 'Hạ tầng & UAV', icon: 'infra' },
  { id: 'results', label: 'Kết quả & Lịch sử', icon: 'results' },
];

const INITIAL_LAYERS: Record<LayerKey, boolean> = {
  roads: true,
  markings: true,
  structures: true,
  terrain: true,
  buildings: true,
  water: true,
  green: true,
  vehicles: true,
  signals: true,
  cameras: true,
  sensors: true,
  uavs: true,
  stations: true,
  vms: true,
  comms: true,
};

const SPEED_OPTIONS = [0.25, 0.5, 1, 2, 4, 8];

function statusTone(st: string): 'ok' | 'warn' | 'danger' | 'info' | 'neutral' {
  if (st === 'RUNNING') return 'ok';
  if (st === 'PAUSED') return 'warn';
  if (st === 'READY') return 'info';
  if (st === 'FAILED' || st === 'STOPPED') return 'danger';
  return 'neutral';
}

function niceScaleMeters(mpp: number): { meters: number; px: number } {
  const targetM = Math.max(5, mpp * 88);
  const mag = 10 ** Math.floor(Math.log10(targetM));
  const norm = targetM / mag;
  const step = norm >= 5 ? 5 : norm >= 2 ? 2 : 1;
  const meters = step * mag;
  return { meters, px: Math.max(40, Math.min(120, Math.round(meters / Math.max(0.01, mpp)))) };
}

export function App() {
  const client = useMemo(
    () =>
      new SessionClient({
        app: 'urban',
        channels: ['session', 'traffic', 'signals', 'uavs', 'optimizer', 'coordination', 'events'],
        maxHz: 5,
      }),
    [],
  );
  const snap = useSyncExternalStore(client.subscribe, client.getSnapshot);

  const [screen, setScreen] = useState<ScreenId>('workspace');
  const [navCollapsed, setNavCollapsed] = useState(false);
  const [layerPanelOpen, setLayerPanelOpen] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({
    traffic: true,
    terrain: false,
    infra: true,
    uav: true,
  });
  const [fullscreen, setFullscreen] = useState(false);
  const [layers, setLayers] = useState<Record<LayerKey, boolean>>(INITIAL_LAYERS);
  const [selected, setSelected] = useState<SelectedEntity | null>(null);
  const [presetKey, setPresetKey] = useState('');

  const [maps, setMaps] = useState<CatalogMapItem[]>([]);
  const [devices, setDevices] = useState<OverlayDevice[]>([]);
  const [scenario, setScenario] = useState<ScenarioInfo | null>(null);
  const [auditItems, setAuditItems] = useState<AuditItem[]>([]);
  const [vehHistory, setVehHistory] = useState<Array<{ t: number; count: number }>>([]);
  const [lastSwitchTimings, setLastSwitchTimings] = useState<Record<string, number> | null>(null);

  const [setupMapKey, setSetupMapKey] = useState('m01');
  const [setupProfile, setSetupProfile] = useState('normal');
  const [setupOptMode, setSetupOptMode] = useState('OBSERVE');

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [switching, setSwitching] = useState(false);
  const [switchStage, setSwitchStage] = useState('');
  const [banner, setBanner] = useState<{ kind: 'info' | 'warn' | 'error'; text: string } | null>(null);

  const [metrics, setMetrics] = useState<EngineMetrics>({
    ready: false,
    loadingStage: 'Đang khởi tạo giao diện 3D',
    revision: null,
    loadedTiles: 0,
    wantedTiles: 0,
    pendingTiles: 0,
    fps: 0,
    idleRender: true,
    frames: 0,
    headingDeg: 0,
    metersPerPixel: 1,
    vehicles: 0,
    signals: 0,
    uavs: 0,
    devices: 0,
    cameras: [],
    followingId: null,
    loadTimings: { manifestMs: null, initialTilesMs: null, firstUsableFrameMs: null, fullSceneReadyMs: null },
    error: null,
  });

  const cesiumHostRef = useRef<HTMLDivElement | null>(null);
  const engineRef = useRef<UrbanCesiumEngine | null>(null);
  const loadedRevRef = useRef<string | null>(null);
  const mapsRef = useRef<CatalogMapItem[]>([]);
  mapsRef.current = maps;

  const canOperate = Boolean(snap.auth?.permissions?.operate);
  const canLifecycle = Boolean(snap.auth?.permissions?.admin || snap.auth?.permissions?.session_lifecycle);
  const status = snap.session?.status ?? 'LOADING';
  const activeMapKey = scenario?.map_key ?? snap.session?.map_id ?? null;
  const activeMapMeta = maps.find((m) => m.map_key === activeMapKey) ?? null;

  useEffect(() => {
    void client.start();
    return () => client.dispose();
  }, [client]);

  useEffect(() => {
    if (!cesiumHostRef.current) return;
    let engine: UrbanCesiumEngine | null = null;
    try {
      engine = new UrbanCesiumEngine(
        cesiumHostRef.current,
        INITIAL_LAYERS,
        (sel) => setSelected(sel),
        (m) => setMetrics(m),
      );
      engineRef.current = engine;
    } catch (err) {
      setBanner({ kind: 'error', text: `Không khởi tạo được không gian 3D: ${String(err)}` });
    }
    const onResize = () => engineRef.current?.resize();
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
      engine?.dispose();
      engineRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (screen === 'workspace') {
      const id = window.setTimeout(() => engineRef.current?.resize(), 60);
      return () => window.clearTimeout(id);
    }
  }, [screen, navCollapsed, fullscreen, selected]);

  const loadAuxData = useCallback(async () => {
    if (!snap.auth) return;
    const [catRes, devRes, scRes, audRes] = await Promise.allSettled([
      client.requestJson<{ maps: CatalogMapItem[] }>('/api/v1/catalog/profiles'),
      client.requestJson<{ items: OverlayDevice[] }>('/api/v1/scene/overlay-devices?limit=800'),
      client.requestJson<ScenarioInfo>('/api/v1/events/scenario'),
      client.requestJson<{ items: AuditItem[] }>('/api/v1/audit?limit=40'),
    ]);
    if (catRes.status === 'fulfilled') setMaps(catRes.value.maps ?? []);
    if (devRes.status === 'fulfilled') {
      const items = devRes.value.items ?? [];
      setDevices(items);
      engineRef.current?.setOverlayDevices(items);
    }
    if (scRes.status === 'fulfilled') setScenario(scRes.value);
    if (audRes.status === 'fulfilled') setAuditItems(audRes.value.items ?? []);
  }, [client, snap.auth]);

  // Initial load & mapRevision switch: use curated operational camera preset!
  useEffect(() => {
    const rev = snap.mapRevision;
    if (!snap.auth || !rev) return;
    if (loadedRevRef.current !== rev) {
      loadedRevRef.current = rev;
      setSelected(null);
      setVehHistory([]);
      void (async () => {
        // Ensure catalog profiles (with curated presets) are loaded first
        let list = mapsRef.current;
        if (!list.length) {
          try {
            const cat = await client.requestJson<{ maps: CatalogMapItem[] }>('/api/v1/catalog/profiles');
            list = cat.maps ?? [];
            setMaps(list);
          } catch {
            // Fall back to manifest operational camera
          }
        }
        const match = list.find((m) => rev.includes(`-${m.map_key}-`));
        const defaultPreset = match?.presets?.[0] ?? null;
        if (defaultPreset) setPresetKey(defaultPreset.preset_id);
        await engineRef.current?.loadActiveScene(rev, defaultPreset);
        await loadAuxData();
      })();
    }
  }, [snap.auth, snap.mapRevision, client, loadAuxData]);

  // Clear stale selection/history & reload runtime overlay devices once a simulation run changes
  const prevRunRef = useRef<string | null>(null);
  useEffect(() => {
    if (!snap.auth || !snap.runId) return;
    if (prevRunRef.current && prevRunRef.current !== snap.runId) {
      setSelected(null);
      setVehHistory([]);
    }
    prevRunRef.current = snap.runId;
    void loadAuxData();
  }, [snap.auth, snap.runId, loadAuxData]);

  // Sample real vehicle counts (bounded 60 points) for Results chart
  useEffect(() => {
    if (!snap.session || snap.session.status !== 'RUNNING') return;
    const t = snap.session.simulation_ms / 1000;
    const count = snap.vehicles.size;
    setVehHistory((prev) => {
      if (prev.length && t - prev[prev.length - 1].t < 0.8) return prev;
      return [...prev.slice(-59), { t, count }];
    });
  }, [snap.session?.simulation_ms, snap.session?.status, snap.vehicles.size]);

  useEffect(() => {
    if (!snap.auth) return;
    if (screen === 'infra' || screen === 'results' || screen === 'events') {
      void loadAuxData();
      const t = window.setInterval(() => void loadAuxData(), 4000);
      return () => window.clearInterval(t);
    }
  }, [screen, snap.auth, loadAuxData]);

  useEffect(() => {
    engineRef.current?.updateLiveState(snap.vehicles, snap.signals, snap.uavs);
  }, [snap.vehicles, snap.signals, snap.uavs, snap.stateSeq]);

  useEffect(() => {
    engineRef.current?.setSelectedId(selected?.id ?? null);
  }, [selected]);

  useEffect(() => {
    if (scenario?.map_key) {
      setSetupMapKey(scenario.map_key);
      if (scenario.profile) setSetupProfile(scenario.profile);
    }
  }, [scenario?.map_key, scenario?.profile]);

  const switchScreenSafely = useCallback((next: ScreenId) => {
    setScreen(next);
    if (next !== 'workspace') {
      setSelected(null);
    }
  }, []);

  // Read-only test verification handle
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__refluxUrban = {
      getMetrics: () => engineRef.current?.getMetrics() ?? null,
      getEngine: () => engineRef.current,
      setScreen,
      setLayerPanelOpen,
      selectFirstVehicle: () => {
        const first = Array.from(snap.vehicles.values())[0];
        if (!first) return false;
        setSelected({
          category: 'Phương tiện giao thông',
          id: first.vehicle_id,
          label: `Phương tiện ${first.vehicle_id}`,
          followable: true,
          geo: first.position,
          fields: [
            { key: 'Mã xe', value: first.vehicle_id },
            { key: 'Loại xe', value: first.type_id === 'car' ? 'Ô tô con' : first.type_id },
            { key: 'Làn hiện tại', value: first.lane_id },
            { key: 'Tốc độ', value: `${(Number(first.speed_mps) * 3.6).toFixed(1)} km/h` },
          ],
        });
        if (first.position) void engineRef.current?.focusGeo(first.position, 90);
        return true;
      },
      selectFirstUav: () => {
        const first = Array.from(snap.uavs.values())[0];
        if (!first) return false;
        setSelected({
          category: 'UAV chỉ huy',
          id: first.uav_id,
          label: first.uav_id,
          followable: true,
          geo: first.position,
          fields: [
            { key: 'Mã UAV', value: first.uav_id },
            { key: 'Vai trò', value: tUavRole(String(first.role)) },
            { key: 'Trạng thái bay', value: tStatus(first.state) },
            { key: 'Mức pin', value: `${Number(first.battery_pct ?? 0).toFixed(1)}%` },
            { key: 'Độ cao thực tế', value: `${Number(first.position?.[2] ?? 0).toFixed(1)} m` },
            { key: 'Trạm phụ trách', value: String(first.station_id ?? '—') },
            { key: 'Nhiệm vụ', value: first.mission_id ? String(first.mission_id) : 'Chưa giao nhiệm vụ' },
          ],
        });
        if (first.position) void engineRef.current?.focusGeo(first.position, 120);
        return true;
      },
      applyPreset: (pid: string) => {
        const p = activeMapMeta?.presets?.find((x) => x.preset_id === pid);
        if (p) {
          setPresetKey(p.preset_id);
          return engineRef.current?.applyPresetObject(p);
        }
        return undefined;
      },
      getState: () => ({
        screen,
        role: snap.auth?.role ?? null,
        capabilities: snap.auth?.capabilities ?? [],
        connectionState: snap.connectionState,
        runId: snap.runId,
        mapRevision: snap.mapRevision,
        sessionStatus: snap.session?.status ?? null,
        simulationMs: snap.session?.simulation_ms ?? 0,
        vehicles: snap.vehicles.size,
        signals: snap.signals.size,
        uavs: snap.uavs.size,
        devices: devices.length,
        mapsCount: maps.length,
        presets: activeMapMeta?.presets?.map((p) => p.preset_id) ?? [],
        lastSwitchTimings,
        metrics: engineRef.current?.getMetrics() ?? metrics,
      }),
      setTopDown: () => engineRef.current?.setTopDown(),
      setPerspective: () => engineRef.current?.setPerspective(),
    };
  }, [screen, snap, devices.length, maps.length, metrics, activeMapMeta, lastSwitchTimings]);

  const handleLifecycle = async (action: string) => {
    if (busyAction) return;
    setBusyAction(action);
    setBanner(null);
    const timeoutMs = action === 'start' || action === 'reset' ? 60000 : 20000;
    try {
      await client.requestJson(`/api/v1/session/${action}`, {
        method: 'POST',
        signal: AbortSignal.timeout(timeoutMs),
      });
    } catch (err) {
      setBanner({ kind: 'error', text: `Không thực hiện được thao tác: ${String(err)}` });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSpeed = async (rate: number) => {
    if (busyAction) return;
    setBusyAction('speed');
    setBanner(null);
    try {
      await client.requestJson('/api/v1/session/speed', {
        method: 'POST',
        body: JSON.stringify({ playback_rate: rate }),
      });
    } catch (err) {
      setBanner({ kind: 'error', text: `Không đổi được tốc độ: ${String(err)}` });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSwitchMap = async (mapKey: string, profile: string | null, optMode?: string, scenarioId?: string) => {
    if (switching) return;
    setSwitching(true);
    setSwitchStage(`Đang gửi yêu cầu chuyển sang ${mapKey.toUpperCase()}…`);
    setSelected(null);
    setBanner(null);
    setVehHistory([]);
    const phaseVi: Record<string, string> = {
      REQUESTED: `Đang tiếp nhận yêu cầu chuyển sang ${mapKey.toUpperCase()}…`,
      PREPARING: `Đang chuẩn bị và xác thực tài nguyên bất biến cho ${mapKey.toUpperCase()}…`,
      STOPPING_OLD_SESSION: 'Đang đóng phiên mô phỏng cũ…',
      STARTING_NEW_SESSION: `Đang khởi tạo hạt nhân mô phỏng ${mapKey.toUpperCase()}…`,
      SYNCHRONIZING: 'Đang đồng bộ trạng thái mô phỏng…',
      RECOVERING: 'Đang khôi phục phiên trước sau lỗi chuyển đổi…',
      READY: 'Hoàn tất chuyển khu vực.',
      FAILED: 'Chuyển khu vực thất bại.',
    };
    const pollId = window.setInterval(() => {
      void client
        .requestJson<{ phase?: string }>('/api/v1/session/switch-status')
        .then((st) => {
          if (st.phase && phaseVi[st.phase]) setSwitchStage(phaseVi[st.phase]);
        })
        .catch(() => {
          // ignore transient poll errors during swap
        });
    }, 450);
    try {
      engineRef.current?.clearScene();
      loadedRevRef.current = null;
      const res = scenarioId
        ? await client.requestJson<{ timings_ms?: Record<string, number> }>(
            `/api/v1/scenarios/${encodeURIComponent(scenarioId)}/apply`,
            { method: 'POST', body: '{}', signal: AbortSignal.timeout(150000) },
          )
        : await client.requestJson<{ timings_ms?: Record<string, number> }>('/api/v1/session/switch-map', {
            method: 'POST',
            body: JSON.stringify({
              map_key: mapKey,
              profile: profile || null,
              optimizer_mode: optMode || setupOptMode,
            }),
            signal: AbortSignal.timeout(150000),
          });
      if (res.timings_ms) setLastSwitchTimings(res.timings_ms);
      setSwitchStage('Đang tải dữ liệu bản đồ và hạ tầng…');
      client.requestResync();
      await loadAuxData();
      setScreen('workspace');
    } catch (err) {
      setBanner({ kind: 'error', text: `Lỗi chuyển khu vực: ${String(err)}` });
    } finally {
      window.clearInterval(pollId);
      setSwitching(false);
      setSwitchStage('');
    }
  };

  const toggleLayer = (k: LayerKey) => {
    setLayers((prev) => {
      const next = { ...prev, [k]: !prev[k] };
      engineRef.current?.setLayer(k, next[k]);
      return next;
    });
  };

  const toggleFullscreen = async () => {
    setFullscreen((f) => !f);
    try {
      if (!document.fullscreenElement) await document.documentElement.requestFullscreen();
      else await document.exitFullscreen();
    } catch {
      // Layout fullscreen still operates
    }
  };

  const optMode = String((snap.observation?.optimizer as Record<string, unknown> | undefined)?.mode ?? '');
  const connTone =
    snap.connectionState === 'connected'
      ? 'ok'
      : snap.connectionState === 'stale'
        ? 'warn'
        : snap.connectionState === 'loading'
          ? 'info'
          : 'danger';

  const scale = niceScaleMeters(metrics.metersPerPixel);
  const tilePct = metrics.wantedTiles > 0 ? Math.round((metrics.loadedTiles / metrics.wantedTiles) * 100) : null;
  const showLoadingCard = switching || (screen === 'workspace' && !metrics.ready && !metrics.error);
  const devDisplayCount = devices.length > 0 ? devices.length : (activeMapMeta?.device_count ?? 0);
  const devDisplayLabel = devices.length > 0 ? 'Thiết bị' : 'Đã cấu hình';

  return (
    <div className={`rf-shell${fullscreen ? ' rf-fullscreen' : ''}`}>
      {/* Header */}
      <header className="rf-header">
        <div className="rf-brand">
          <Icon name="workspace" size={18} />
          <span>ReFlux</span>
          <span className="rf-brand-sub">Mô phỏng đô thị</span>
        </div>
        {activeMapMeta && (
          <span className="rf-hdr-chip">
            {activeMapMeta.map_key.toUpperCase()} — {activeMapMeta.title}
          </span>
        )}
        <div className="rf-spacer" />
        <span className={`rf-hdr-chip role-${snap.auth?.role ?? 'OBSERVER'}`}>
          {tRole(snap.auth?.role)}
        </span>
        <button className="rf-hdr-btn" onClick={() => client.retry()} title="Kết nối lại máy chủ mô phỏng">
          <Icon name="refresh" size={14} />
          <span>Kết nối lại</span>
        </button>
        <button className="rf-hdr-btn" onClick={() => void toggleFullscreen()} title={fullscreen ? 'Thoát toàn màn hình' : 'Toàn màn hình'}>
          <Icon name={fullscreen ? 'minimize' : 'fullscreen'} size={14} />
          <span>{fullscreen ? 'Thu gọn' : 'Toàn màn hình'}</span>
        </button>
      </header>

      {/* Simulation Control Toolbar */}
      <div className="rf-toolbar">
        <StatusPill tone={statusTone(status)} label={tStatus(status)} />
        <span className="rf-clock" data-testid="sim-clock">
          {snap.session ? `${(snap.session.simulation_ms / 1000).toLocaleString('vi-VN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} giây` : '—'}
        </span>
        <span className="rf-sep" />

        <button
          className="rf-btn primary"
          disabled={!canLifecycle || switching || Boolean(busyAction) || !['READY', 'STOPPED'].includes(status)}
          onClick={() => void handleLifecycle('start')}
        >
          <Icon name="play" size={13} /> Bắt đầu
        </button>
        <button
          className="rf-btn"
          disabled={!canOperate || switching || Boolean(busyAction) || status !== 'RUNNING'}
          onClick={() => void handleLifecycle('pause')}
        >
          <Icon name="pause" size={13} /> Tạm dừng
        </button>
        <button
          className="rf-btn"
          disabled={!canOperate || switching || Boolean(busyAction) || status !== 'PAUSED'}
          onClick={() => void handleLifecycle('resume')}
        >
          <Icon name="play" size={13} /> Tiếp tục
        </button>
        <button
          className="rf-btn"
          disabled={!canOperate || switching || Boolean(busyAction) || status !== 'PAUSED'}
          onClick={() => void handleLifecycle('step')}
          title="Tiến thêm một bước mô phỏng"
        >
          <Icon name="step" size={13} /> Bước
        </button>
        <button
          className="rf-btn"
          disabled={!canLifecycle || switching || Boolean(busyAction) || !['RUNNING', 'PAUSED', 'STOPPED', 'FAILED'].includes(status)}
          onClick={() => void handleLifecycle('reset')}
        >
          <Icon name="reset" size={13} /> Đặt lại
        </button>
        <button
          className="rf-btn danger"
          disabled={!canLifecycle || switching || Boolean(busyAction) || !['READY', 'RUNNING', 'PAUSED', 'FAILED'].includes(status)}
          onClick={() => void handleLifecycle('stop')}
        >
          <Icon name="stop" size={13} /> Dừng
        </button>

        <span className="rf-sep" />
        <label className="rf-meta" htmlFor="sim-speed">Tốc độ</label>
        <select
          id="sim-speed"
          className="rf-select"
          disabled={!canLifecycle || switching || Boolean(busyAction)}
          value={snap.session?.playback_rate ?? 1}
          onChange={(e) => void handleSpeed(Number(e.target.value))}
        >
          {SPEED_OPTIONS.map((r) => (
            <option key={r} value={r}>{r}x</option>
          ))}
        </select>

        <div className="rf-spacer" />
        <span className="rf-meta">
          Điều phối: <strong>{optMode ? (OPTIMIZER_MODE_LABELS['vi-VN'][optMode]?.label ?? optMode) : 'Chưa kích hoạt'}</strong>
        </span>
      </div>

      {/* Body */}
      <div className={`rf-body${navCollapsed ? ' nav-collapsed' : ''}${selected && screen === 'workspace' ? ' with-inspector' : ''}`}>
        <nav className="rf-nav" aria-label="Điều hướng chính">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              data-nav={item.id}
              className={`rf-nav-item${screen === item.id ? ' active' : ''}`}
              onClick={() => switchScreenSafely(item.id)}
              title={item.label}
              aria-current={screen === item.id ? 'page' : undefined}
            >
              <Icon name={item.icon} size={16} />
              {!navCollapsed && <span>{item.label}</span>}
            </button>
          ))}
          <div className="rf-nav-collapse">
            <button
              className="rf-nav-item"
              onClick={() => setNavCollapsed((c) => !c)}
              title={navCollapsed ? 'Mở rộng thanh điều hướng' : 'Thu gọn thanh điều hướng'}
            >
              <Icon name="panel" size={16} />
              {!navCollapsed && <span>Thu gọn</span>}
            </button>
          </div>
        </nav>

        <main className="rf-center">
          {/* Persistent Single Cesium 3D Map */}
          <div className={`rf-cesium-layer${screen === 'workspace' ? '' : ' hidden'}`}>
            <div ref={cesiumHostRef} id="reflux-cesium-host" className="rf-cesium-host" />

            {/* Top-left compact camera preset + collapsible grouped layer panel */}
            <div className="rf-map-top-left">
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <button
                  className={`rf-btn${layerPanelOpen ? ' active' : ''}`}
                  onClick={() => setLayerPanelOpen((x) => !x)}
                  title="Bật hoặc tắt bảng lớp dữ liệu"
                >
                  <Icon name="layers" size={14} />
                  <span>Lớp dữ liệu</span>
                </button>
                {activeMapMeta?.presets && activeMapMeta.presets.length > 0 && (
                  <select
                    aria-label="Góc nhìn khu vực"
                    className="rf-select"
                    value={presetKey}
                    onChange={(e) => {
                      setPresetKey(e.target.value);
                      const p = activeMapMeta.presets.find((x) => x.preset_id === e.target.value);
                      if (p) void engineRef.current?.applyPresetObject(p);
                    }}
                  >
                    {activeMapMeta.presets.map((p) => (
                      <option key={p.preset_id} value={p.preset_id}>{p.label}</option>
                    ))}
                  </select>
                )}
              </div>

              {layerPanelOpen && (
                <div className="rf-layer-panel" role="region" aria-label="Bảng lớp dữ liệu">
                  {LAYER_GROUPS.map((grp) => {
                    const open = expandedGroups[grp.id] ?? false;
                    return (
                      <div key={grp.id} className="rf-layer-group">
                        <button
                          className="rf-layer-group-btn"
                          onClick={() => setExpandedGroups((prev) => ({ ...prev, [grp.id]: !open }))}
                        >
                          <span>{grp.label}</span>
                          <Icon name={open ? 'chevronDown' : 'chevronRight'} size={14} />
                        </button>
                        {open && grp.layers.map((ly) => (
                          <label key={ly.key} className="rf-layer-row">
                            <input type="checkbox" checked={layers[ly.key]} onChange={() => toggleLayer(ly.key)} />
                            <span>{ly.label}</span>
                          </label>
                        ))}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Top-right compact simulation KPI chips */}
            <div className="rf-map-top-right">
              <span className="rf-hud-chip">
                {metrics.pendingTiles > 0
                  ? `Tải ô bản đồ ${metrics.loadedTiles}/${metrics.wantedTiles}`
                  : metrics.idleRender && metrics.ready
                    ? 'Tĩnh'
                    : `${metrics.fps} FPS`}
              </span>
              <span className="rf-hud-chip">Xe: {snap.vehicles.size}</span>
              <span className="rf-hud-chip">UAV: {snap.uavs.size}</span>
              <span className="rf-hud-chip">{devDisplayLabel}: {devDisplayCount}</span>
            </div>

            {/* Floating map navigation controls */}
            <div className="rf-nav-controls" role="toolbar" aria-label="Điều khiển góc nhìn">
              <button className="rf-btn icon-only" onClick={() => engineRef.current?.zoomBy('in')} title="Phóng to" aria-label="Phóng to">
                <Icon name="zoomIn" size={15} />
              </button>
              <button className="rf-btn icon-only" onClick={() => engineRef.current?.zoomBy('out')} title="Thu nhỏ" aria-label="Thu nhỏ">
                <Icon name="zoomOut" size={15} />
              </button>
              <button className="rf-btn icon-only" onClick={() => void engineRef.current?.setTopDown()} title="Góc nhìn từ trên xuống" aria-label="Góc nhìn từ trên xuống">
                <Icon name="compass" size={15} />
              </button>
              <button className="rf-btn icon-only" onClick={() => void engineRef.current?.setPerspective()} title="Góc nhìn phối cảnh 3D" aria-label="Góc nhìn phối cảnh 3D">
                <Icon name="camera" size={15} />
              </button>
              <button
                className="rf-btn icon-only"
                onClick={() => {
                  const first = activeMapMeta?.presets?.[0];
                  if (first) {
                    setPresetKey(first.preset_id);
                    void engineRef.current?.applyPresetObject(first);
                  }
                }}
                title="Đặt lại góc nhìn khu vực chính"
                aria-label="Đặt lại góc nhìn khu vực chính"
              >
                <Icon name="target" size={15} />
              </button>
              {metrics.followingId && (
                <button className="rf-btn icon-only active" onClick={() => engineRef.current?.stopFollow()} title="Ngừng theo dõi đối tượng" aria-label="Ngừng theo dõi đối tượng">
                  <Icon name="close" size={15} />
                </button>
              )}
            </div>

            {/* Real camera-derived North Compass & Scale Bar */}
            <div className="rf-scale-compass" aria-label="La bàn và tỷ lệ bản đồ">
              <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <span style={{ display: 'inline-flex', transform: `rotate(${-metrics.headingDeg}deg)` }}>
                  <Icon name="compass" size={15} />
                </span>
                <span>B {metrics.headingDeg}°</span>
              </div>
              <div className="rf-scale-bar">
                <div className="rf-scale-line" style={{ width: scale.px }} />
                <span>{scale.meters >= 1000 ? `${(scale.meters / 1000).toLocaleString('vi-VN')} km` : `${scale.meters} m`}</span>
              </div>
            </div>
          </div>

          {/* Progressive Loading Stage Overlay */}
          {showLoadingCard && (
            <div className="rf-loading-overlay">
              <LoadingProgress
                stage={switching ? switchStage || 'Đang khởi tạo SUMO…' : metrics.loadingStage}
                percent={switching ? null : tilePct}
                detail={
                  switching
                    ? 'Đang đóng phiên cũ và nạp dữ liệu khu vực mới…'
                    : metrics.wantedTiles > 0
                      ? `Đã tải ${metrics.loadedTiles}/${metrics.wantedTiles} ô bản đồ`
                      : null
                }
              />
            </div>
          )}

          {/* Other 5 Screens */}
          {screen === 'maps' && (
            <MapSelectionScreen
              maps={maps}
              activeMapKey={activeMapKey}
              activeProfile={scenario?.profile ?? null}
              canSwitch={canLifecycle}
              switching={switching}
              onPickForSetup={(mk, prof) => {
                setSetupMapKey(mk);
                setSetupProfile(prof ?? '');
                setScreen('setup');
              }}
              onSwitchNow={(mk, prof) => void handleSwitchMap(mk, prof)}
            />
          )}
          {screen === 'setup' && (
            <ScenarioStudioScreen
              client={client}
              maps={maps}
              selectedMapKey={setupMapKey}
              selectedProfile={setupProfile}
              optimizerMode={setupOptMode}
              activeStatus={status}
              canSwitch={canLifecycle}
              canOperate={canOperate}
              switching={switching}
              onChangeMap={(mk) => {
                setSetupMapKey(mk);
                const m = maps.find((x) => x.map_key === mk);
                const dp = m?.profiles.find((p) => p.id === 'normal')?.id ?? m?.profiles[0]?.id ?? '';
                setSetupProfile(dp);
              }}
              onChangeProfile={setSetupProfile}
              onChangeOptimizerMode={setSetupOptMode}
              onApply={() => void handleSwitchMap(setupMapKey, setupProfile || null, setupOptMode)}
              onApplySavedScenario={(sid, mk, prof, optM) => void handleSwitchMap(mk, prof, optM, sid)}
            />
          )}
          {screen === 'events' && (
            <EventManagerStudioScreen
              client={client}
              scenario={scenario}
              snap={snap}
              canOperate={canOperate}
              onEventMarkersChange={(markers) => engineRef.current?.setEventMarkers(markers)}
              onPreviewGeo={(geo, label) => {
                setScreen('workspace');
                window.setTimeout(() => void engineRef.current?.focusGeo(geo, 120), 80);
                setSelected({
                  category: 'Xem trước đối tượng sự kiện',
                  id: label,
                  label,
                  geo,
                  followable: false,
                  fields: [
                    { key: 'Mã đối tượng', value: label },
                    { key: 'Trạng thái', value: 'Xem trước không gian (chưa áp dụng)' },
                    { key: 'Tọa độ', value: `${geo[1].toFixed(6)}, ${geo[0].toFixed(6)}` },
                  ],
                });
              }}
            />
          )}
          {screen === 'infra' && (
            <InfrastructureInspectorScreen
              devices={devices}
              configuredCount={activeMapMeta?.device_count ?? 0}
              snap={snap}
              onFocusDevice={(d) => {
                if (d.geo) {
                  void engineRef.current?.focusGeo(d.geo, 125);
                  const fields: Array<{ key: string; value: string }> = [
                    { key: 'Mã thiết bị', value: d.device_id },
                    { key: 'Loại', value: tDeviceType(d.device_type) },
                    { key: 'Trạng thái', value: tStatus(d.operational_state) },
                    { key: 'Sức khỏe', value: tStatus(d.health_state) },
                    { key: 'Kết nối', value: tStatus(d.connectivity_state) },
                    { key: 'Trạm / Cụm', value: String(d.station_id ?? d.cluster_id ?? '—') },
                    { key: 'Nguồn gốc', value: tProvenance(d.source_provenance ?? 'SIMULATED') },
                  ];
                  if (d.battery_pct != null) fields.push({ key: 'Mức pin', value: `${Number(d.battery_pct).toFixed(1)}%` });
                  if (d.mission_id) fields.push({ key: 'Nhiệm vụ', value: String(d.mission_id) });
                  setSelected({
                    category: d.device_type,
                    id: d.device_id,
                    label: d.display_name || d.device_id,
                    geo: d.geo,
                    followable: d.device_type.includes('UAV') || ['COMMAND', 'SCOUT', 'GUIDE', 'SIGNAL'].includes(d.device_type),
                    fields,
                  });
                }
              }}
              onSwitchScreen={setScreen}
            />
          )}
          {screen === 'results' && (
            <ReplayResultsScreen snap={snap} auditItems={auditItems} vehHistory={vehHistory} />
          )}

          {/* Notifications */}
          {(banner || snap.error || metrics.error || snap.connectionState === 'disconnected' || snap.connectionState === 'stale') && (
            <div
              className={`rf-banner ${
                banner?.kind === 'error' || metrics.error || snap.error || snap.connectionState === 'disconnected'
                  ? 'error'
                  : banner?.kind === 'info'
                    ? 'info'
                    : 'warn'
              }`}
              role="status"
            >
              {banner?.text ??
                metrics.error ??
                snap.error ??
                (snap.connectionState === 'disconnected'
                  ? 'Mất kết nối máy chủ — đang tự động kết nối lại…'
                  : 'Dữ liệu trễ quá 3 giây — vui lòng kiểm tra phiên mô phỏng.')}
            </div>
          )}
        </main>

        {/* Right Context Inspector (only on 3D workspace screen — UI-02) */}
        {selected && screen === 'workspace' && (
          <aside className="rf-inspector">
            <div className="rf-inspector-head">
              <span>{selected.label}</span>
              <button className="rf-btn icon-only" style={{ height: 24, width: 24 }} onClick={() => setSelected(null)} aria-label="Đóng bảng thông tin">
                <Icon name="close" size={14} />
              </button>
            </div>
            <div className="rf-inspector-body">
              <div style={{ marginBottom: 10 }}>
                <span className="rf-tag blue">{selected.category}</span>
              </div>
              <dl className="rf-kv">
                {selected.fields.map((f) => (
                  <div key={f.key} style={{ display: 'contents' }}>
                    <dt>{f.key}</dt>
                    <dd>{f.value}</dd>
                  </div>
                ))}
              </dl>
              <div style={{ display: 'flex', gap: 6, marginTop: 14, flexWrap: 'wrap' }}>
                {selected.geo && (
                  <button className="rf-btn" onClick={() => void engineRef.current?.focusGeo(selected.geo!, 110)}>
                    <Icon name="target" size={13} /> Phóng tới
                  </button>
                )}
                {selected.followable && (
                  <button
                    className={`rf-btn${metrics.followingId === selected.id ? ' active' : ' primary'}`}
                    onClick={() =>
                      metrics.followingId === selected.id
                        ? engineRef.current?.stopFollow()
                        : engineRef.current?.followEntity(selected.id)
                    }
                  >
                    <Icon name="follow" size={13} />
                    {metrics.followingId === selected.id ? 'Ngừng theo dõi' : 'Theo dõi'}
                  </button>
                )}
              </div>
            </div>
          </aside>
        )}
      </div>

      {/* Bottom Status Bar */}
      <footer className="rf-footer">
        <span className={`rf-conn-${connTone}`}>{tConn(snap.connectionState)}</span>
        <span>Độ trễ: {snap.latencyMs !== null ? `${snap.latencyMs} ms` : '—'}</span>
        <span>Khu vực: {activeMapKey ? activeMapKey.toUpperCase() : '—'}</span>
        <span>Phương tiện: {snap.vehicles.size}</span>
        <div className="rf-spacer" />
        <span title={`Revision: ${snap.mapRevision ?? '—'} · Seq: ${snap.stateSeq} · Gaps: ${snap.gaps} · Resync: ${snap.resyncs}`}>
          Chu kỳ: {snap.session?.tick ?? 0}
        </span>
        <span>OSM · Copernicus DSM · Kenney / Visual V2</span>
      </footer>
    </div>
  );
}
