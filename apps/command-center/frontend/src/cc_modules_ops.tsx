/**
 * OC-06E.2 — Events, Experiments, Unified Audit Logs, and Settings modules.
 */

import { useState } from 'react';
import { Icon } from '../../../../shared/ui/icons';
import {
  EVENT_CASE_LABELS,
  OPTIMIZER_MODE_LABELS,
  fmtActionSummaryVi,
  fmtDurationVi,
  tConn,
  tEventKind,
  tRole,
  tStatus,
} from '../../../../shared/ui/i18n';
import type { ClientSnapshotState, SessionClient } from '../../../../shared/ui/sessionClient';
import { fmtErrorVi, fmtVal, type SpeedUnit, type UnifiedAuditRow } from './cc_types';
import type { GisOverviewPayload } from './overview_gis';

export function EventsModule({
  client,
  gis,
  eventPhase,
  managedEvents,
  capabilities,
  currentRunEvents,
  role,
  runId,
  sessionStatus,
  onRefresh,
}: {
  client: SessionClient;
  gis: GisOverviewPayload | null;
  eventPhase: string | null;
  managedEvents: Record<string, unknown> | null;
  capabilities: Array<Record<string, unknown>>;
  currentRunEvents: Array<{ event_kind: string; at_ms: number; payload: Record<string, unknown> }>;
  role: string | null;
  runId: string | null;
  sessionStatus: string;
  onRefresh: () => void;
}) {
  const canOperate = (role === 'OPERATOR' || role === 'ADMIN') && (sessionStatus === 'RUNNING' || sessionStatus === 'PAUSED');
  const [evCat, setEvCat] = useState('construction');
  const [targetLane, setTargetLane] = useState('');
  const [durationS, setDurationS] = useState('30');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: 'ok' | 'bad'; text: string } | null>(null);

  const evList = (managedEvents?.events ?? []) as Array<Record<string, unknown>>;
  const caseKey = String(gis?.event_plan?.case ?? '');
  const caseInfo = EVENT_CASE_LABELS['vi-VN'][caseKey];

  const restoreEvent = async (eventId: string) => {
    setBusy(true);
    setMsg(null);
    try {
      await client.requestJson(`/api/v1/events/managed/${encodeURIComponent(eventId)}/restore`, {
        method: 'POST',
        expectedRunId: runId,
      });
      setMsg({ tone: 'ok', text: `Đã gửi lệnh khôi phục sự kiện ${eventId}.` });
      onRefresh();
    } catch (err) {
      setMsg({ tone: 'bad', text: fmtErrorVi(err) });
    } finally {
      setBusy(false);
    }
  };

  const createEvent = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const res = await client.requestJson<Record<string, unknown>>('/api/v1/events/managed', {
        method: 'POST',
        expectedRunId: runId,
        body: JSON.stringify({
          category: evCat,
          name: `Sự kiện ${evCat}`,
          immediate: true,
          restore_s: Number(durationS) > 0 ? Number(durationS) : undefined,
          targets: targetLane.trim() ? [targetLane.trim()] : [],
        }),
      });
      setMsg({ tone: 'ok', text: `Đã tạo sự kiện ${String(res.event_id ?? '')} (${tStatus(String(res.status ?? ''))}).` });
      setTargetLane('');
      onRefresh();
    } catch (err) {
      setMsg({ tone: 'bad', text: fmtErrorVi(err) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="cc-module-page" data-screen="events">
      <div className="cc-module-head">
        <div>
          <h2>Sự kiện vận hành</h2>
          <p>Dùng chung bộ quản lý sự kiện và sổ cái khôi phục làn của hệ thống. Không tạo engine sự kiện thứ hai.</p>
        </div>
        <button type="button" className="cc-btn-sm" onClick={onRefresh}>
          <Icon name="refresh" size={13} /> Làm mới
        </button>
      </div>

      {msg && <div className={`cc-notice ${msg.tone}`} role="status">{msg.text}</div>}

      <div className="cc-grid-2">
        <div className="cc-card">
          <h3>Sự kiện kịch bản gốc</h3>
          {gis?.event_plan ? (
            <dl className="details">
              <div><dt>Loại sự kiện</dt><dd>{caseInfo?.name ?? caseKey}</dd></div>
              <div><dt>Trạng thái</dt><dd>{tStatus(eventPhase)}</dd></div>
              <div><dt>Số làn ảnh hưởng</dt><dd>{gis.event_plan.affected_lanes.length} làn</dd></div>
              <div><dt>Khung thời gian</dt><dd>{gis.event_plan.start_s != null ? `${fmtVal(gis.event_plan.start_s, 0)}–${fmtVal(gis.event_plan.end_s, 0)} s` : 'Theo kịch bản'}</dd></div>
            </dl>
          ) : <p className="muted">Kịch bản hiện hành không có sự kiện đóng làn gốc.</p>}
        </div>

        <div className="cc-card">
          <h3>Kích hoạt sự kiện vận hành</h3>
          <div className="cc-form-grid">
            <label className="cc-form-field">Loại sự kiện
              <select value={evCat} onChange={(e) => setEvCat(e.target.value)} disabled={!canOperate}>
                {capabilities.length > 0
                  ? capabilities.map((c) => {
                      const k = String(c.category ?? c.id ?? '');
                      const lbl = String(c.label_vi ?? k);
                      const sup = String(c.support ?? 'SUPPORTED');
                      return <option key={k} value={k}>{lbl}{sup === 'PARTIAL' ? ' (một phần)' : ''}</option>;
                    })
                  : <option value="construction">construction</option>}
              </select>
            </label>
            <label className="cc-form-field">Làn mục tiêu
              <input type="text" value={targetLane} onChange={(e) => setTargetLane(e.target.value)} placeholder="lane_id…" disabled={!canOperate} />
            </label>
            <label className="cc-form-field">Thời lượng (s)
              <input type="number" min="5" value={durationS} onChange={(e) => setDurationS(e.target.value)} disabled={!canOperate} />
            </label>
          </div>
          <button type="button" className="cc-btn-sm primary" disabled={busy || !canOperate} onClick={() => void createEvent()}>
            Kích hoạt sự kiện
          </button>
          <p className="muted" style={{ fontSize: 12, marginTop: 6 }}>
            Các loại đánh dấu (một phần) như ưu tiên xe khẩn cấp hoặc thời tiết bất lợi phản ánh đúng giới hạn thực thi hiện hành của backend.
          </p>
        </div>
      </div>

      <div className="cc-card">
        <h3>Danh sách sự kiện đang quản lý ({evList.length})</h3>
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead><tr><th>Mã</th><th>Loại</th><th>Trạng thái</th><th>Làn mục tiêu</th><th>Thao tác</th></tr></thead>
            <tbody>
              {evList.map((e) => {
                const eid = String(e.event_id ?? '');
                const st = String(e.status ?? '');
                return (
                  <tr key={eid}>
                    <td className="cc-mono">{eid}</td>
                    <td>{String(e.category ?? e.name ?? '—')}</td>
                    <td>{tStatus(st)}</td>
                    <td className="cc-mono">{Array.isArray(e.targets) ? e.targets.join(', ') || '—' : (Array.isArray(e.target_lanes) ? e.target_lanes.join(', ') || '—' : '—')}</td>
                    <td>
                      {['ACTIVE', 'SCHEDULED'].includes(st) && (
                        <button type="button" className="cc-btn-sm danger" disabled={busy || !canOperate} onClick={() => void restoreEvent(eid)}>
                          Khôi phục
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
              {evList.length === 0 && <tr><td colSpan={5} className="muted">Chưa có sự kiện vận hành nào được tạo trong phiên này.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      <div className="cc-card">
        <h3>Dòng sự kiện trực tiếp WebSocket V2 ({currentRunEvents.length})</h3>
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead><tr><th>Giờ thực</th><th>Loại</th><th>Nội dung</th></tr></thead>
            <tbody>
              {currentRunEvents.slice(0, 20).map((e, i) => (
                <tr key={i}>
                  <td className="cc-mono">{new Date(e.at_ms).toLocaleTimeString('vi-VN')}</td>
                  <td>{tEventKind(e.event_kind)}</td>
                  <td>{fmtActionSummaryVi(e.event_kind, e.payload)}</td>
                </tr>
              ))}
              {currentRunEvents.length === 0 && <tr><td colSpan={3} className="muted">Chưa có sự kiện trực tiếp.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function ExperimentsModule({
  snap,
  gis,
  scenarios,
  optimizerMode,
}: {
  snap: ClientSnapshotState;
  gis: GisOverviewPayload | null;
  scenarios: Array<Record<string, unknown>>;
  optimizerMode: string | null;
}) {
  return (
    <div className="cc-module-page" data-screen="experiments">
      <div className="cc-module-head">
        <div>
          <h2>Thí nghiệm &amp; Phiên kịch bản</h2>
          <p>Thông tin cấu hình, seed, hồ sơ nhu cầu và danh mục kịch bản từ Scenario Studio hiện có.</p>
        </div>
        <span className="cc-pill info">{scenarios.length} kịch bản</span>
      </div>

      <div className="cc-notice">
        Chạy hàng loạt đa-seed, so sánh thống kê và lưu trữ replay dài hạn nằm ngoài phạm vi phiên này. Để chỉnh sửa/tạo kịch bản mới, sử dụng Scenario Studio trong ứng dụng Urban Simulator.
      </div>

      <div className="cc-card">
        <h3>Phiên mô phỏng đang hoạt động</h3>
        <dl className="details">
          <div><dt>Bản đồ</dt><dd className="cc-mono">{gis?.map_key?.toUpperCase() ?? snap.session?.map_id ?? '—'}</dd></div>
          <div><dt>Revision bản đồ</dt><dd className="cc-mono">{snap.mapRevision ?? '—'}</dd></div>
          <div><dt>Run ID</dt><dd className="cc-mono">{snap.runId ?? 'Chưa khởi chạy'}</dd></div>
          <div><dt>Hồ sơ nhu cầu</dt><dd>{gis?.profile ?? 'normal'}</dd></div>
          <div><dt>Seed</dt><dd className="cc-mono">{snap.session?.seed ?? '—'}</dd></div>
          <div><dt>Chế độ điều phối</dt><dd>{optimizerMode ? (OPTIMIZER_MODE_LABELS['vi-VN'][optimizerMode]?.label ?? optimizerMode) : '—'}</dd></div>
          <div><dt>Trạng thái phiên</dt><dd>{tStatus(snap.session?.status)}</dd></div>
          <div><dt>Sự kiện kịch bản</dt><dd>{gis?.event_plan?.case ?? 'Không có'}</dd></div>
        </dl>
      </div>

      <div className="cc-card">
        <h3>Danh mục kịch bản gốc &amp; kịch bản tùy chỉnh</h3>
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead><tr><th>Mã</th><th>Tên kịch bản</th><th>Nguồn</th><th>Bản đồ</th><th>Hồ sơ</th><th>Hash cấu hình</th></tr></thead>
            <tbody>
              {scenarios.slice(0, 40).map((s) => (
                <tr key={String(s.scenario_id ?? s.id)}>
                  <td className="cc-mono">{String(s.scenario_id ?? s.id)}</td>
                  <td>{String(s.name ?? s.label ?? '—')}</td>
                  <td>{s.source === 'BUILTIN' || s.built_in ? 'Gốc (bất biến)' : 'Tùy chỉnh'}</td>
                  <td className="cc-mono">{String(s.map_key ?? '—').toUpperCase()}</td>
                  <td>{String(s.profile ?? '—')}</td>
                  <td className="cc-mono">{String(s.config_hash ?? '').slice(0, 12) || '—'}</td>
                </tr>
              ))}
              {scenarios.length === 0 && <tr><td colSpan={6} className="muted">Chưa tải được danh mục kịch bản.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function AuditModule({
  rows,
  onRefresh,
}: {
  rows: UnifiedAuditRow[];
  onRefresh: () => void;
}) {
  const [catFilter, setCatFilter] = useState('all');
  const [sevFilter, setSevFilter] = useState('all');
  const [srcFilter, setSrcFilter] = useState('all');
  const [q, setQ] = useState('');

  const filtered = rows.filter((r) => {
    if (catFilter !== 'all' && String(r.category ?? r.source) !== catFilter) return false;
    if (sevFilter !== 'all' && String(r.severity ?? 'INFO') !== sevFilter) return false;
    if (srcFilter !== 'all' && r.source !== srcFilter) return false;
    if (q.trim()) {
      const hay = `${r.action ?? ''} ${r.target ?? ''} ${r.actor ?? ''} ${r.status ?? ''}`.toLowerCase();
      if (!hay.includes(q.toLowerCase())) return false;
    }
    return true;
  });

  return (
    <div className="cc-module-page" data-screen="audit">
      <div className="cc-module-head">
        <div>
          <h2>Nhật ký điều hành hợp nhất</h2>
          <p>Gộp và khử trùng từ bộ tối ưu, thiết bị chấp hành, điều phối UAV, sự kiện và xác thực phiên hiện tại. Tách rõ giờ mô phỏng và giờ thực.</p>
        </div>
        <button type="button" className="cc-btn-sm" onClick={onRefresh}>
          <Icon name="refresh" size={13} /> Làm mới
        </button>
      </div>

      <div className="cc-toolbar-row">
        <input type="search" placeholder="Lọc hành động, đích, tác nhân…" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={catFilter} onChange={(e) => setCatFilter(e.target.value)} aria-label="Lọc nhóm">
          <option value="all">Mọi nhóm</option>
          <option value="optimizer">Tối ưu</option>
          <option value="actuator">Thiết bị chấp hành</option>
          <option value="coordination">Điều phối</option>
          <option value="event">Sự kiện</option>
          <option value="auth">Xác thực / Từ chối</option>
          <option value="session">Phiên</option>
        </select>
        <select value={sevFilter} onChange={(e) => setSevFilter(e.target.value)} aria-label="Lọc mức độ">
          <option value="all">Mọi mức</option>
          <option value="INFO">Thông tin</option>
          <option value="WARN">Cảnh báo</option>
          <option value="ERROR">Lỗi / Bị chặn</option>
        </select>
        <select value={srcFilter} onChange={(e) => setSrcFilter(e.target.value)} aria-label="Lọc nguồn">
          <option value="all">Mọi nguồn</option>
          <option value="optimizer">optimizer</option>
          <option value="infrastructure">infrastructure</option>
          <option value="coordination">coordination</option>
          <option value="events">events</option>
          <option value="transport">transport</option>
        </select>
      </div>

      <div className="cc-card">
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead>
              <tr><th>Giờ mô phỏng (s)</th><th>Giờ thực</th><th>Nguồn</th><th>Mức</th><th>Tác nhân</th><th>Hành động</th><th>Đích</th><th>Kết quả</th></tr>
            </thead>
            <tbody>
              {filtered.slice(0, 120).map((r, i) => (
                <tr key={`${r.source}-${r.id ?? i}-${i}`}>
                  <td className="cc-mono">{r.at_s != null ? fmtVal(r.at_s, 1) : '—'}</td>
                  <td className="cc-mono">{r.wall_ms ? new Date(r.wall_ms).toLocaleTimeString('vi-VN') : '—'}</td>
                  <td>{r.source}</td>
                  <td>
                    <span className={`cc-pill ${r.severity === 'ERROR' ? 'bad' : r.severity === 'WARN' ? 'warn' : 'info'}`}>
                      {r.severity ?? 'INFO'}
                    </span>
                  </td>
                  <td>{r.actor ?? '—'}</td>
                  <td className="cc-mono">{r.action ?? '—'}</td>
                  <td className="cc-mono">{r.target ?? '—'}</td>
                  <td>{tStatus(String(r.status ?? ''))}</td>
                </tr>
              ))}
              {filtered.length === 0 && <tr><td colSpan={8} className="muted">Chưa có bản ghi kiểm toán phù hợp bộ lọc.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function SettingsModule({
  client,
  snap,
  gis,
  speedUnit,
  onSpeedUnitChange,
  onResetLayers,
}: {
  client: SessionClient;
  snap: ClientSnapshotState;
  gis: GisOverviewPayload | null;
  speedUnit: SpeedUnit;
  onSpeedUnitChange: (u: SpeedUnit) => void;
  onResetLayers: () => void;
}) {
  const perms =
    snap.auth?.role === 'ADMIN'
      ? ['Xem giám sát', 'Phê duyệt / Từ chối đề xuất', 'Điều động UAV & Sự kiện', 'Đổi chế độ tối ưu', 'Điều khiển phiên']
      : snap.auth?.role === 'OPERATOR'
        ? ['Xem giám sát', 'Phê duyệt / Từ chối đề xuất', 'Điều động UAV & Sự kiện', 'Điều khiển thiết bị an toàn']
        : ['Chỉ xem giám sát (Read-only)'];

  return (
    <div className="cc-module-page" data-screen="settings">
      <div className="cc-module-head">
        <div>
          <h2>Cài đặt &amp; Chẩn đoán kết nối</h2>
          <p>Thông tin phiên xác thực tự động, quyền hạn thực tế và tùy chọn hiển thị. Mã bí mật không bao giờ hiển thị.</p>
        </div>
        <button type="button" className="primary cc-icon-btn" onClick={() => client.retry()}>
          <Icon name="refresh" size={14} /> Kết nối lại
        </button>
      </div>

      <div className="cc-grid-2">
        <div className="cc-card">
          <h3>Phiên WebSocket Transport V2</h3>
          <dl className="details">
            <div><dt>Máy chủ</dt><dd>{location.host}</dd></div>
            <div><dt>Trạng thái kết nối</dt><dd>{tConn(snap.connectionState)}</dd></div>
            <div><dt>Vai trò xác thực</dt><dd>{tRole(snap.auth?.role)}</dd></div>
            <div><dt>Cơ chế xác thực</dt><dd>{snap.auth?.auth_method === 'cookie' ? 'Cookie HttpOnly tự động' : 'Chưa xác định'}</dd></div>
            <div><dt>Khu vực / Hồ sơ</dt><dd>{gis ? `${gis.map_key.toUpperCase()} · ${gis.profile ?? 'normal'}` : '—'}</dd></div>
            <div><dt>Run ID</dt><dd className="cc-mono">{snap.runId ?? 'Chưa bắt đầu phiên chạy'}</dd></div>
            <div><dt>Revision bản đồ</dt><dd className="cc-mono">{snap.mapRevision ?? '—'}</dd></div>
            <div><dt>Độ trễ / Bỏ gói cũ</dt><dd>{snap.latencyMs !== null ? `${snap.latencyMs} ms` : '—'} / {snap.discardedStale}</dd></div>
            <div><dt>Chu kỳ / Gap / Resync</dt><dd>{snap.stateSeq} / {snap.gaps} / {snap.resyncs}</dd></div>
          </dl>
          <h3 style={{ marginTop: 14 }}>Quyền hạn hiện hành</h3>
          <div className="cc-perm-list">
            {perms.map((p) => <span className="cc-pill ok" key={p}>{p}</span>)}
          </div>
        </div>

        <div className="cc-card">
          <h3>Tùy chọn hiển thị</h3>
          <label className="cc-form-field">Đơn vị vận tốc
            <select value={speedUnit} onChange={(e) => onSpeedUnitChange(e.target.value as SpeedUnit)}>
              <option value="kmh">Kilômét / giờ (km/h)</option>
              <option value="mps">Mét / giây (m/s)</option>
            </select>
          </label>
          <div style={{ marginTop: 14 }}>
            <button type="button" className="cc-btn-sm" onClick={onResetLayers}>
              Khôi phục mặc định lớp bản đồ GIS
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
