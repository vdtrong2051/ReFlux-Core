/**
 * OC-06E.3 — ReFlux CSGT Web (responsive Mobile / Tablet / Desktop field application).
 * Reuses shared SessionClient (app="csgt"), WebSocket V2, RBAC, SVG icons, and Vietnamese i18n.
 * Strictly distinguishes field reports (FIELD_REPORT) from SUMO ground truth.
 */

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { SessionClient } from '../../../../shared/ui/sessionClient';
import { Icon, type IconName } from '../../../../shared/ui/icons';
import { fmtDurationVi, tConn, tRole, tStatus } from '../../../../shared/ui/i18n';
import './style.css';

type ScreenId = 'overview' | 'map' | 'tasks' | 'report' | 'approvals' | 'history';

const SCREENS: ReadonlyArray<{ id: ScreenId; label: string; short: string; icon: IconName }> = [
  { id: 'overview', label: 'Tổng quan khu vực', short: 'Tổng quan', icon: 'workspace' },
  { id: 'map', label: 'Bản đồ hiện trường', short: 'Bản đồ', icon: 'maps' },
  { id: 'tasks', label: 'Nhiệm vụ được giao', short: 'Nhiệm vụ', icon: 'layers' },
  { id: 'report', label: 'Báo cáo sự cố', short: 'Báo cáo', icon: 'events' },
  { id: 'approvals', label: 'Phê duyệt điều hành', short: 'Duyệt', icon: 'sliders' },
  { id: 'history', label: 'Kết quả & Lịch sử', short: 'Lịch sử', icon: 'info' },
];

interface FieldTask {
  task_id: string;
  title: string;
  scope: string;
  target: string;
  assigned_to: string;
  priority: string;
  status: string;
  created_sim_s: number;
  note?: string;
}

interface FieldReport {
  report_id: string;
  kind: string;
  location: string;
  description: string;
  severity: string;
  status: string;
  submitted_by: string;
  submitted_sim_s: number;
  confirmed_by?: string | null;
  provenance: string;
}

interface GisBrief {
  map_key: string;
  native_revision: string;
  origin: { lon: number; lat: number };
  bounds: { minLon: number; maxLon: number; minLat: number; maxLat: number };
  lines: Array<[number, Array<[number, number]>]>;
  event_plan?: { case?: string; affected_lanes: string[]; polylines: Array<Array<[number, number]>> } | null;
}

function FieldMiniMap({
  gis,
  vehiclePositions,
  signalPositions,
}: {
  gis: GisBrief | null;
  vehiclePositions: Array<[number, number]>;
  signalPositions: Array<{ lon: number; lat: number; state?: string }>;
}) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const cv = ref.current;
    if (!cv || !gis) return;
    const rect = cv.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(1, rect.width);
    const h = Math.max(1, rect.height);
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
    const ctx = cv.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#EDF2F7';
    ctx.fillRect(0, 0, w, h);

    const o = gis.origin;
    const rad = (o.lat * Math.PI) / 180;
    const proj = (lon: number, lat: number): [number, number] => [
      (lon - o.lon) * 111320 * Math.cos(rad),
      (lat - o.lat) * 110540,
    ];
    const a = proj(gis.bounds.minLon, gis.bounds.minLat);
    const b = proj(gis.bounds.maxLon, gis.bounds.maxLat);
    const minX = Math.min(a[0], b[0]);
    const maxX = Math.max(a[0], b[0]);
    const minY = Math.min(a[1], b[1]);
    const maxY = Math.max(a[1], b[1]);
    const scale = Math.max(0.02, Math.min((w - 24) / Math.max(100, maxX - minX), (h - 24) / Math.max(100, maxY - minY)));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    const scr = (lon: number, lat: number): [number, number] => {
      const [wx, wy] = proj(lon, lat);
      return [(wx - cx) * scale + w / 2, -(wy - cy) * scale + h / 2];
    };

    ctx.strokeStyle = '#94A3B8';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (const [lvl, pts] of gis.lines) {
      if (lvl > 3 || pts.length < 2) continue;
      for (let i = 0; i < pts.length; i++) {
        const [x, y] = scr(pts[i][0], pts[i][1]);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
    }
    ctx.stroke();

    if (gis.event_plan?.polylines?.length) {
      ctx.strokeStyle = '#DC2626';
      ctx.lineWidth = 3;
      ctx.beginPath();
      for (const pl of gis.event_plan.polylines) {
        for (let i = 0; i < pl.length; i++) {
          const [x, y] = scr(pl[i][0], pl[i][1]);
          if (i === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
      }
      ctx.stroke();
    }

    for (const sg of signalPositions) {
      const [x, y] = scr(sg.lon, sg.lat);
      ctx.fillStyle = sg.state?.includes('G') || sg.state?.includes('g') ? '#16A34A' : sg.state?.includes('y') ? '#D97706' : '#DC2626';
      ctx.beginPath();
      ctx.arc(x, y, 2.2, 0, Math.PI * 2);
      ctx.fill();
    }

    ctx.fillStyle = '#2563EB';
    ctx.beginPath();
    for (const [lon, lat] of vehiclePositions) {
      const [x, y] = scr(lon, lat);
      ctx.moveTo(x + 2.8, y);
      ctx.arc(x, y, 2.8, 0, Math.PI * 2);
    }
    ctx.fill();
  }, [gis, vehiclePositions, signalPositions]);

  return (
    <div className="csgt-map-box" data-testid="csgt-map">
      <canvas ref={ref} aria-label="Bản đồ hiện trường CSGT" />
      <div className="csgt-map-meta">
        {gis ? `${gis.map_key.toUpperCase()} · ${gis.lines.length.toLocaleString('vi-VN')} đoạn đường · ${vehiclePositions.length} xe trực tiếp` : 'Chờ dữ liệu bản đồ…'}
      </div>
    </div>
  );
}

function CsgtApp() {
  const client = useMemo(
    () =>
      new SessionClient({
        app: 'csgt',
        channels: ['session', 'traffic', 'signals', 'uavs', 'optimizer', 'coordination', 'events'],
        maxHz: 3,
      }),
    [],
  );
  const snap = useSyncExternalStore(client.subscribe, client.getSnapshot);

  const [screen, setScreen] = useState<ScreenId>('overview');
  const [gis, setGis] = useState<GisBrief | null>(null);
  const [tasks, setTasks] = useState<FieldTask[]>([]);
  const [reports, setReports] = useState<FieldReport[]>([]);
  const [decisions, setDecisions] = useState<Array<Record<string, unknown>>>([]);
  const [audit, setAudit] = useState<Array<Record<string, unknown>>>([]);
  const [msg, setMsg] = useState<{ tone: 'ok' | 'warn' | 'bad'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  // Forms
  const [taskTitle, setTaskTitle] = useState('');
  const [taskTarget, setTaskTarget] = useState('');
  const [taskPrio, setTaskPrio] = useState('HIGH');
  const [repKind, setRepKind] = useState('INCIDENT');
  const [repLoc, setRepLoc] = useState('');
  const [repDesc, setRepDesc] = useState('');
  const [repSev, setRepSev] = useState('HIGH');

  const abortRef = useRef<AbortController | null>(null);
  const runGenRef = useRef(0);

  useEffect(() => {
    void client.start();
    return () => {
      abortRef.current?.abort();
      client.dispose();
    };
  }, [client]);

  const fmtErrVi = (e: unknown): string => {
    const s = String(e ?? '');
    if (s.includes('FIELD_CAPABILITY_REQUIRED')) return 'Tài khoản chưa được cấp quyền thao tác hiện trường (field.operate).';
    if (s.includes('SUPERVISOR_REQUIRED')) return 'Chỉ cán bộ giám sát (field.supervise) hoặc Quản trị mới được xác nhận báo cáo.';
    if (s.includes('MISSING_AREA_SCOPE') || s.includes('INVALID_AREA_SCOPE')) return 'Tài khoản thiếu hoặc có phạm vi khu vực không hợp lệ.';
    if (s.includes('INVALID_REPORT_ACTION')) return 'Hành động xác nhận báo cáo không hợp lệ.';
    if (s.includes('CROSS_AREA_FORBIDDEN') || s.includes('CROSS_MAP_FORBIDDEN')) return 'Từ chối: thao tác nằm ngoài khu vực được phân công.';
    if (s.includes('TASK_NOT_ASSIGNED_TO_ACTOR')) return 'Từ chối: nhiệm vụ được giao cho cán bộ khác.';
    if (s.includes('TASK_EXPIRED') || s.includes('DECISION_EXPIRED')) return 'Lệnh/đề xuất đã hết hạn theo đồng hồ mô phỏng.';
    if (s.includes('DUPLICATE_OR_ALREADY_APPROVED')) return 'Đề xuất này đã được phê duyệt trước đó.';
    if (s.includes('RUN_EXPIRED') || s.includes('MAP_REVISION_MISMATCH')) return 'Phiên hoặc bản đồ đã thay đổi, vui lòng tải lại.';
    if (s.includes('OPERATOR_REQUIRED') || s.includes('ADMIN_REQUIRED')) return 'Không đủ thẩm quyền thực hiện thao tác này.';
    return 'Thao tác không thể hoàn tất. Vui lòng kiểm tra trạng thái phiên và thử lại.';
  };

  // Clear run-scoped state immediately when switching runs/maps so stale records never leak across runs
  useEffect(() => {
    abortRef.current?.abort();
    setGis(null);
    setTasks([]);
    setReports([]);
    setDecisions([]);
    setAudit([]);
  }, [snap.runGeneration]);

  const loadAll = useCallback(async () => {
    const cur = client.getSnapshot();
    if (!cur.auth || cur.connectionState !== 'connected') return;
    const st = String(cur.session?.status ?? '');
    if (st === 'SWITCHING' || st === 'INITIALIZING') return;
    abortRef.current?.abort();
    const ac = new AbortController();
    abortRef.current = ac;
    const gen = cur.runGeneration;
    runGenRef.current = gen;
    const runActive = st === 'RUNNING' || st === 'PAUSED';
    const isCurrent = () => !ac.signal.aborted && client.getSnapshot().runGeneration === gen;
    const handleReadErr = (e: unknown, allowNoOptimizer = false) => {
      if (!isCurrent()) return;
      const s = String(e ?? '');
      if (s.includes('AbortError') || s.includes('STALE_RESPONSE_DISCARDED') || s.includes('RUN_EXPIRED_LOCAL')) return;
      if (allowNoOptimizer && s.includes('NO_ACTIVE_OPTIMIZER')) return;
      if (s.includes('HTTP_401') || s.includes('HTTP_403') || s.includes('HTTP_500') || s.includes('HTTP_503')) {
        setMsg({ tone: 'bad', text: fmtErrVi(e) });
      }
    };
    const opt = { signal: ac.signal, expectedRunId: cur.runId };
    // AUD-A6 scope guard: do not request field data outside the authenticated map.
    const identity = cur.auth as unknown as { area_scope?: string; role?: string };
    const session = cur.session as unknown as { scenario_id?: string } | null;
    const assignedMap = identity.area_scope?.split(':')[0]?.toLowerCase();
    const currentMap = session?.scenario_id?.toLowerCase();
    if (assignedMap && currentMap && assignedMap !== currentMap && identity.role !== 'ADMIN') {
      setTasks([]); setReports([]); setDecisions([]); setAudit([]);
      setMsg({ tone: 'bad', text: 'Phiên hiện tại nằm ngoài khu vực được phân công.' });
      return;
    }


    void client.requestJson<{ items: FieldTask[] }>('/api/v1/field/tasks', opt)
      .then((r) => { if (isCurrent()) setTasks(r.items ?? []); })
      .catch((e) => handleReadErr(e));
    void client.requestJson<{ items: FieldReport[] }>('/api/v1/field/reports', opt)
      .then((r) => { if (isCurrent()) setReports(r.items ?? []); })
      .catch((e) => handleReadErr(e));
    // Only query optimizer decisions when a run is actually active (avoids HTTP 409 NO_ACTIVE_OPTIMIZER in READY/switching)
    if (runActive) {
      void client.requestJson<{ items: Array<Record<string, unknown>> }>('/api/v1/optimizer/decisions?limit=50', opt)
        .then((r) => { if (isCurrent()) setDecisions(r.items ?? []); })
        .catch((e) => handleReadErr(e, true));
    } else if (isCurrent()) {
      setDecisions([]);
    }
    void client.requestJson<{ items: Array<Record<string, unknown>> }>('/api/v1/audit?limit=80', opt)
      .then((r) => { if (isCurrent()) setAudit(r.items ?? []); })
      .catch((e) => handleReadErr(e));
  }, [client]);

  useEffect(() => {
    const st = String(snap.session?.status ?? '');
    if (st === 'SWITCHING' || st === 'INITIALIZING') {
      abortRef.current?.abort();
      return;
    }
    if (!snap.auth || snap.connectionState !== 'connected') return;
    const ac = new AbortController();
    const gen = snap.runGeneration;
    void client.requestJson<GisBrief>('/api/v1/gis/overview', { signal: ac.signal, expectedRunId: snap.runId })
      .then((g) => { if (!ac.signal.aborted && client.getSnapshot().runGeneration === gen) setGis(g); })
      .catch(() => {});
    void loadAll();
    return () => ac.abort();
  }, [snap.auth, snap.connectionState, snap.mapRevision, snap.runId, snap.runGeneration, snap.session?.status, client, loadAll]);

  useEffect(() => {
    if (!snap.auth || snap.connectionState !== 'connected') return;
    void loadAll();
  }, [screen, snap.auth, snap.connectionState, loadAll]);

  // Refresh live proposals while on approvals screen during an active RUNNING session
  useEffect(() => {
    if (!snap.auth || snap.connectionState !== 'connected') return;
    if (screen !== 'approvals' || snap.session?.status !== 'RUNNING') return;
    const t = window.setInterval(() => void loadAll(), 2000);
    return () => window.clearInterval(t);
  }, [screen, snap.auth, snap.connectionState, snap.session?.status, loadAll]);

  // Verification hook
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__refluxCsgt = {
      setScreen,
      getState: () => ({
        screen,
        role: snap.auth?.role ?? null,
        connectionState: snap.connectionState,
        runId: snap.runId,
        mapRevision: snap.mapRevision,
        sessionStatus: snap.session?.status ?? null,
        tasksCount: tasks.length,
        reportsCount: reports.length,
        pendingProposals: decisions.filter((d) => d.approval_state === 'PROPOSED').length,
      }),
    };
  }, [screen, snap, tasks.length, reports.length, decisions]);

  const role = snap.auth?.role ?? null;
  const canOperate = role === 'OPERATOR' || role === 'ADMIN';
  const idHeaders = (): Record<string, string> => {
    const h: Record<string, string> = {};
    if (snap.runId) h['X-Reflux-Expected-Run-Id'] = snap.runId;
    if (snap.mapRevision) h['X-Reflux-Expected-Map-Revision'] = snap.mapRevision;
    return h;
  };

  const createTask = async () => {
    if (!taskTitle.trim()) return;
    setBusy(true); setMsg(null);
    try {
      await client.requestJson('/api/v1/field/tasks', {
        method: 'POST',
        expectedRunId: snap.runId,
        headers: idHeaders(),
        body: JSON.stringify({ title: taskTitle.trim(), target: taskTarget.trim() || 'Khu vực hiện trường', priority: taskPrio }),
      });
      setTaskTitle(''); setTaskTarget('');
      setMsg({ tone: 'ok', text: 'Đã giao nhiệm vụ hiện trường.' });
      void loadAll();
    } catch (e) {
      setMsg({ tone: 'bad', text: fmtErrVi(e) });
    } finally { setBusy(false); }
  };

  const updateTask = async (id: string, status: string) => {
    setBusy(true); setMsg(null);
    try {
      await client.requestJson(`/api/v1/field/tasks/${encodeURIComponent(id)}/status`, {
        method: 'POST',
        expectedRunId: snap.runId,
        headers: idHeaders(),
        body: JSON.stringify({ status }),
      });
      setMsg({ tone: 'ok', text: `Đã cập nhật nhiệm vụ ${id} → ${tStatus(status)}.` });
      void loadAll();
    } catch (e) {
      setMsg({ tone: 'bad', text: fmtErrVi(e) });
    } finally { setBusy(false); }
  };

  const submitReport = async () => {
    if (!repLoc.trim() || !repDesc.trim()) {
      setMsg({ tone: 'warn', text: 'Vui lòng nhập đầy đủ vị trí và mô tả sự cố.' });
      return;
    }
    setBusy(true); setMsg(null);
    try {
      await client.requestJson('/api/v1/field/reports', {
        method: 'POST',
        expectedRunId: snap.runId,
        headers: idHeaders(),
        body: JSON.stringify({ kind: repKind, location: repLoc.trim(), description: repDesc.trim(), severity: repSev }),
      });
      setRepLoc(''); setRepDesc('');
      setMsg({ tone: 'ok', text: 'Đã gửi báo cáo hiện trường (nguồn: FIELD_REPORT).' });
      void loadAll();
    } catch (e) {
      setMsg({ tone: 'bad', text: fmtErrVi(e) });
    } finally { setBusy(false); }
  };

  const confirmReport = async (id: string, action: 'CONFIRM' | 'DISMISS') => {
    setBusy(true); setMsg(null);
    try {
      await client.requestJson(`/api/v1/field/reports/${encodeURIComponent(id)}/confirm`, {
        method: 'POST',
        expectedRunId: snap.runId,
        headers: idHeaders(),
        body: JSON.stringify({ action }),
      });
      setMsg({ tone: 'ok', text: `Đã ${action === 'CONFIRM' ? 'xác nhận' : 'đóng'} báo cáo ${id}.` });
      void loadAll();
    } catch (e) {
      setMsg({ tone: 'bad', text: fmtErrVi(e) });
    } finally { setBusy(false); }
  };

  const decideProposal = async (id: string, action: 'approve' | 'reject') => {
    setBusy(true); setMsg(null);
    try {
      const r = await client.requestJson<Record<string, unknown>>(`/api/v1/optimizer/decisions/${encodeURIComponent(id)}/${action}`, {
        method: 'POST',
        expectedRunId: snap.runId,
        headers: idHeaders(),
        body: action === 'reject' ? JSON.stringify({ reason: 'csgt_field_reject' }) : undefined,
      });
      setMsg({ tone: 'ok', text: `${action === 'approve' ? 'Phê duyệt' : 'Từ chối'} ${id}: ${String(r.execution_result ?? r.approval_state ?? 'OK')}.` });
      void loadAll();
    } catch (e) {
      setMsg({ tone: 'bad', text: fmtErrVi(e) });
    } finally { setBusy(false); }
  };

  const vehPositions = useMemo(
    () => Array.from(snap.vehicles.values()).filter((v) => v.position).map((v) => [v.position![0], v.position![1]] as [number, number]),
    [snap.vehicles],
  );
  const pendingProposals = decisions.filter((d) => d.approval_state === 'PROPOSED');
  const activeTasks = tasks.filter((t) => ['ASSIGNED', 'ACKNOWLEDGED', 'IN_PROGRESS'].includes(t.status));
  const simS = (snap.session?.simulation_ms ?? 0) / 1000;
  const connTone = snap.connectionState === 'connected' ? 'ok' : snap.connectionState === 'stale' ? 'warn' : 'bad';

  return (
    <div className="csgt-shell">
      <header className="csgt-header">
        <div className="csgt-brand">
          <div className="csgt-brand-mark" aria-hidden="true"><Icon name="shield" size={20} /></div>
          <div>
            <strong>ReFlux · CSGT Hiện trường</strong>
            <small>{gis ? `KHU VỰC ${gis.map_key.toUpperCase()}` : 'ĐANG ĐỒNG BỘ'}</small>
          </div>
        </div>
        <div className="csgt-header-meta">
          <span className={`csgt-badge ${connTone}`}>{tConn(snap.connectionState)}</span>
          <span className="csgt-badge">{tRole(role)}</span>
          <button type="button" className="csgt-btn" style={{ minHeight: 28, padding: '2px 8px', fontSize: 12 }} onClick={() => client.retry()}>
            <Icon name="refresh" size={13} /> Kết nối lại
          </button>
        </div>
      </header>

      <div className="csgt-body">
        <nav className="csgt-nav" aria-label="Điều hướng CSGT">
          {SCREENS.map((s) => (
            <button
              key={s.id}
              type="button"
              data-csgt-nav={s.id}
              className={`csgt-nav-btn${screen === s.id ? ' active' : ''}`}
              onClick={() => setScreen(s.id)}
            >
              <Icon name={s.icon} size={17} />
              <span>{s.short}</span>
            </button>
          ))}
        </nav>

        <main className="csgt-main">
          {msg && <div className={`csgt-notice ${msg.tone}`} role="status">{msg.text}</div>}

          {screen === 'overview' && (
            <div data-csgt-screen="overview">
              <div className="csgt-kpis">
                <div className="csgt-kpi"><span>Phương tiện trực tiếp</span><strong>{snap.session?.status === 'RUNNING' ? snap.vehicles.size : '—'}</strong><small>SUMO đồng bộ</small></div>
                <div className="csgt-kpi"><span>Nhiệm vụ đang mở</span><strong>{activeTasks.length}</strong><small>tổng {tasks.length} nhiệm vụ</small></div>
                <div className="csgt-kpi"><span>Báo cáo hiện trường</span><strong>{reports.length}</strong><small>{reports.filter((r) => r.status === 'CONFIRMED').length} đã xác nhận</small></div>
                <div className="csgt-kpi"><span>Đề xuất chờ duyệt</span><strong>{pendingProposals.length}</strong><small>từ bộ tối ưu</small></div>
              </div>
              <div className="csgt-card">
                <h2>Khu vực phụ trách &amp; Trạng thái phiên</h2>
                <p className="csgt-muted">
                  Bản đồ: <strong className="csgt-mono">{gis?.map_key?.toUpperCase() ?? '—'}</strong> · Trạng thái: <strong>{tStatus(snap.session?.status)}</strong> · Đồng hồ mô phỏng: <strong>{fmtDurationVi(simS)}</strong>
                </p>
                <p className="csgt-muted">Run ID: <span className="csgt-mono">{snap.runId ?? 'Chưa khởi chạy'}</span></p>
                <div className="csgt-actions">
                  <button type="button" className="csgt-btn primary" onClick={() => setScreen('report')}><Icon name="events" size={14} /> Gửi báo cáo sự cố</button>
                  <button type="button" className="csgt-btn" onClick={() => setScreen('tasks')}><Icon name="layers" size={14} /> Xem nhiệm vụ</button>
                  <button type="button" className="csgt-btn" onClick={() => setScreen('approvals')}><Icon name="sliders" size={14} /> Phê duyệt đề xuất</button>
                </div>
              </div>
            </div>
          )}

          {screen === 'map' && (
            <div data-csgt-screen="map">
              <div className="csgt-card">
                <h2>Bản đồ hiện trường &amp; Sự kiện đang mở</h2>
                <p className="csgt-muted">Đường đỏ thể hiện đoạn tuyến sự kiện kịch bản gốc; chấm xanh là phương tiện SUMO trực tiếp.</p>
                <FieldMiniMap gis={gis} vehiclePositions={vehPositions} signalPositions={[]} />
              </div>
              <div className="csgt-card">
                <h3>Báo cáo hiện trường gần nhất ({reports.length})</h3>
                <p className="csgt-muted">Tách biệt rõ với ground truth SUMO.</p>
                <div className="csgt-table-wrap">
                  <table className="csgt-table">
                    <thead><tr><th>Vị trí</th><th>Loại</th><th>Mức độ</th><th>Trạng thái</th></tr></thead>
                    <tbody>
                      {reports.slice(0, 6).map((r) => (
                        <tr key={r.report_id}><td>{r.location}</td><td>{r.kind}</td><td>{r.severity}</td><td><span className="csgt-pill info">{r.status}</span></td></tr>
                      ))}
                      {reports.length === 0 && <tr><td colSpan={4} className="csgt-muted">Chưa có báo cáo hiện trường.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {screen === 'tasks' && (
            <div data-csgt-screen="tasks">
              <div className="csgt-card">
                <h2>Giao nhiệm vụ hiện trường</h2>
                <div className="csgt-form">
                  <label className="csgt-field">Tiêu đề nhiệm vụ<input value={taskTitle} onChange={(e) => setTaskTitle(e.target.value)} placeholder="Phân luồng nút giao..." disabled={!canOperate} /></label>
                  <label className="csgt-field">Vị trí / Đích<input value={taskTarget} onChange={(e) => setTaskTarget(e.target.value)} placeholder="Ngã ba Huế / Edge..." disabled={!canOperate} /></label>
                  <label className="csgt-field">Mức ưu tiên
                    <select value={taskPrio} onChange={(e) => setTaskPrio(e.target.value)} disabled={!canOperate}>
                      <option value="LOW">Thấp</option><option value="MEDIUM">Trung bình</option><option value="HIGH">Cao</option><option value="CRITICAL">Nghiêm trọng</option>
                    </select>
                  </label>
                </div>
                <div className="csgt-actions">
                  <button type="button" className="csgt-btn primary" disabled={busy || !canOperate || !taskTitle.trim()} onClick={() => void createTask()}>Tạo nhiệm vụ</button>
                </div>
              </div>
              <div className="csgt-card">
                <h3>Danh sách nhiệm vụ ({tasks.length})</h3>
                <div className="csgt-table-wrap">
                  <table className="csgt-table">
                    <thead><tr><th>Mã</th><th>Nội dung</th><th>Ưu tiên</th><th>Trạng thái</th><th>Thao tác</th></tr></thead>
                    <tbody>
                      {tasks.map((t) => (
                        <tr key={t.task_id}>
                          <td className="csgt-mono">{t.task_id}</td>
                          <td>{t.title} <div className="csgt-muted">{t.target}</div></td>
                          <td>{t.priority}</td>
                          <td><span className={`csgt-pill ${t.status === 'COMPLETED' ? 'ok' : 'info'}`}>{t.status}</span></td>
                          <td>
                            {t.status === 'ASSIGNED' && <button type="button" className="csgt-btn" disabled={!canOperate || busy} onClick={() => void updateTask(t.task_id, 'ACKNOWLEDGED')}>Tiếp nhận</button>}
                            {t.status === 'ACKNOWLEDGED' && <button type="button" className="csgt-btn primary" disabled={!canOperate || busy} onClick={() => void updateTask(t.task_id, 'IN_PROGRESS')}>Thực hiện</button>}
                            {t.status === 'IN_PROGRESS' && <button type="button" className="csgt-btn primary" disabled={!canOperate || busy} onClick={() => void updateTask(t.task_id, 'COMPLETED')}>Hoàn thành</button>}
                          </td>
                        </tr>
                      ))}
                      {tasks.length === 0 && <tr><td colSpan={5} className="csgt-muted">Chưa có nhiệm vụ được giao trong phiên này.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {screen === 'report' && (
            <div data-csgt-screen="report">
              <div className="csgt-card">
                <h2>Báo cáo sự cố hiện trường</h2>
                <div className="csgt-notice warn">Báo cáo được gắn nguồn gốc <strong>FIELD_REPORT</strong> để phân biệt với dữ liệu cảm biến và ground truth SUMO.</div>
                <div className="csgt-form">
                  <label className="csgt-field">Loại sự cố
                    <select value={repKind} onChange={(e) => setRepKind(e.target.value)} disabled={!canOperate}>
                      <option value="INCIDENT">Va chạm / Sự cố</option><option value="CONGESTION">Ùn tắc kéo dài</option><option value="FLOODING">Ngập cục bộ</option><option value="OBSTACLE">Vật cản đường</option>
                    </select>
                  </label>
                  <label className="csgt-field">Mức độ
                    <select value={repSev} onChange={(e) => setRepSev(e.target.value)} disabled={!canOperate}>
                      <option value="LOW">Thấp</option><option value="MEDIUM">Trung bình</option><option value="HIGH">Cao</option><option value="CRITICAL">Nghiêm trọng</option>
                    </select>
                  </label>
                  <label className="csgt-field full">Vị trí<input value={repLoc} onChange={(e) => setRepLoc(e.target.value)} placeholder="Ví dụ: Cầu Hòa Xuân - hướng Đông" disabled={!canOperate} /></label>
                  <label className="csgt-field full">Mô tả hiện trường<textarea rows={3} value={repDesc} onChange={(e) => setRepDesc(e.target.value)} placeholder="Mô tả tình trạng làn đường, mật độ xe..." disabled={!canOperate} /></label>
                </div>
                <div className="csgt-actions">
                  <button type="button" className="csgt-btn primary" disabled={busy || !canOperate} onClick={() => void submitReport()}>Gửi báo cáo</button>
                </div>
              </div>
              <div className="csgt-card">
                <h3>Báo cáo đã gửi ({reports.length})</h3>
                <div className="csgt-table-wrap">
                  <table className="csgt-table">
                    <thead><tr><th>Mã</th><th>Vị trí / Mô tả</th><th>Nguồn</th><th>Trạng thái</th><th>Xác nhận</th></tr></thead>
                    <tbody>
                      {reports.map((r) => (
                        <tr key={r.report_id}>
                          <td className="csgt-mono">{r.report_id}</td>
                          <td><strong>{r.location}</strong><div className="csgt-muted">{r.description}</div></td>
                          <td className="csgt-mono">{r.provenance}</td>
                          <td><span className={`csgt-pill ${r.status === 'CONFIRMED' ? 'ok' : r.status === 'DISMISSED' ? 'bad' : 'warn'}`}>{r.status}</span></td>
                          <td>
                            {r.status === 'SUBMITTED' && (
                              <div style={{ display: 'flex', gap: 6 }}>
                                <button type="button" className="csgt-btn primary" disabled={!canOperate || busy} onClick={() => void confirmReport(r.report_id, 'CONFIRM')}>Xác nhận</button>
                                <button type="button" className="csgt-btn danger" disabled={!canOperate || busy} onClick={() => void confirmReport(r.report_id, 'DISMISS')}>Bỏ qua</button>
                              </div>
                            )}
                          </td>
                        </tr>
                      ))}
                      {reports.length === 0 && <tr><td colSpan={5} className="csgt-muted">Chưa có báo cáo nào.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {screen === 'approvals' && (
            <div data-csgt-screen="approvals">
              <div className="csgt-card">
                <h2>Đề xuất điều hành chờ phê duyệt ({pendingProposals.length})</h2>
                <p className="csgt-muted">Mọi quyết định đều đi qua bộ kiểm tra thẩm quyền, Run ID, revision bản đồ và an toàn tín hiệu của server.</p>
                <div className="csgt-table-wrap">
                  <table className="csgt-table">
                    <thead><tr><th>Mã</th><th>Hành động</th><th>Đích</th><th>Hết hạn</th><th>Thao tác</th></tr></thead>
                    <tbody>
                      {pendingProposals.map((d) => {
                        const did = String(d.decision_id ?? '');
                        return (
                          <tr key={did}>
                            <td className="csgt-mono">{did}</td>
                            <td>{String(d.action_type ?? '—')}</td>
                            <td className="csgt-mono">{String(d.target ?? '—')}</td>
                            <td className="csgt-mono">{String(d.expires_at_s ?? '—')} s</td>
                            <td>
                              <div style={{ display: 'flex', gap: 6 }}>
                                <button type="button" className="csgt-btn primary" disabled={!canOperate || busy} onClick={() => void decideProposal(did, 'approve')}>Phê duyệt</button>
                                <button type="button" className="csgt-btn danger" disabled={!canOperate || busy} onClick={() => void decideProposal(did, 'reject')}>Từ chối</button>
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                      {pendingProposals.length === 0 && <tr><td colSpan={5} className="csgt-muted">Hiện không có đề xuất tối ưu chờ duyệt.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {screen === 'history' && (
            <div data-csgt-screen="history">
              <div className="csgt-card">
                <h2>Kết quả &amp; Lịch sử vận hành ({audit.length})</h2>
                <div className="csgt-table-wrap">
                  <table className="csgt-table">
                    <thead><tr><th>Sim (s)</th><th>Nguồn</th><th>Tác nhân</th><th>Hành động</th><th>Kết quả</th></tr></thead>
                    <tbody>
                      {audit.slice(0, 60).map((a, i) => (
                        <tr key={i}>
                          <td className="csgt-mono">{a.at_s != null ? String(a.at_s) : '—'}</td>
                          <td>{String(a.source ?? '—')}</td>
                          <td>{String(a.actor ?? '—')}</td>
                          <td className="csgt-mono">{String(a.action ?? '—')}</td>
                          <td>{String(a.status ?? '—')}</td>
                        </tr>
                      ))}
                      {audit.length === 0 && <tr><td colSpan={5} className="csgt-muted">Chưa có bản ghi lịch sử.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
        </main>
      </div>

      <footer className="csgt-footer">
        <span>Trạng thái: {tStatus(snap.session?.status)} · Thời gian: {fmtDurationVi(simS)}</span>
        <span>Revision: <span className="csgt-mono">{snap.mapRevision ?? '—'}</span></span>
      </footer>
    </div>
  );
}

createRoot(document.getElementById('root')!).render(<CsgtApp />);
