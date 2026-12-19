/**
 * OC-06E.2 — IOC, Guard Stations, Zones/Clusters, UAV Fleet, and Infrastructure Management modules.
 */

import { useState } from 'react';
import { Icon } from '../../../../shared/ui/icons';
import {
  tDeviceType,
  tProvenance,
  tStatus,
  tUavRole,
} from '../../../../shared/ui/i18n';
import type { SessionClient } from '../../../../shared/ui/sessionClient';
import type { UavStateV2 } from '../../../../shared/contracts/session_v1';
import {
  fmtErrorVi,
  fmtVal,
  type ClusterSummaryPayload,
  type ReconciliationPayload,
} from './cc_types';
import type { GisOverviewPayload } from './overview_gis';

export function IocModule({
  coordination,
  stations,
  clusters,
  optimizerStatus,
  gis,
}: {
  coordination: Record<string, unknown> | null;
  stations: Array<Record<string, unknown>>;
  clusters: ClusterSummaryPayload | null;
  optimizerStatus: Record<string, unknown> | null;
  gis: GisOverviewPayload | null;
}) {
  const iocAvailable = coordination?.ioc_available !== false;
  const stationAvail = (coordination?.station_available ?? {}) as Record<string, boolean>;
  const reqCounts = (coordination?.request_counts ?? {}) as Record<string, number>;
  const recentReqs = (coordination?.recent_requests ?? []) as Array<Record<string, unknown>>;
  const directives = (optimizerStatus?.coordination_directives ?? []) as Array<Record<string, unknown>>;
  const iocDevice = (gis?.devices ?? []).find((d) => d.device_type.toUpperCase().includes('IOC'));
  const fallbackActive = Boolean(optimizerStatus?.fallback_active);

  return (
    <div className="cc-module-page" data-screen="ioc">
      <div className="cc-module-head">
        <div>
          <h2>Trung tâm điều hành IOC</h2>
          <p>Trạng thái phân cấp điều phối 4 cấp, phân công cụm, yêu cầu UAV và chỉ thị phối hợp giám sát.</p>
        </div>
        <span className={`cc-pill ${iocAvailable ? 'ok' : 'bad'}`}>
          {iocAvailable ? 'IOC trực tuyến' : 'IOC ngoại tuyến (vận hành cục bộ)'}
        </span>
      </div>

      <div className="cc-card">
        <h3>Kiến trúc thẩm quyền hiện hành</h3>
        <div className="cc-hierarchy">
          <span className="cc-hier-node">IOC ({iocDevice?.device_id ?? 'chưa cấu hình'})</span>
          <Icon name="chevronRight" size={14} />
          <span className="cc-hier-node">Trạm gác ({stations.length || Object.keys(stationAvail).length})</span>
          <Icon name="chevronRight" size={14} />
          <span className="cc-hier-node">UAV chỉ huy</span>
          <Icon name="chevronRight" size={14} />
          <span className="cc-hier-node">UAV thành viên</span>
        </div>
        <p className="muted" style={{ fontSize: 12.5, marginTop: 6 }}>
          Thiết bị cố định (camera, cảm biến, đèn tín hiệu, VMS) liên kết trực tiếp với Trạm gác phụ trách, không buộc đi qua UAV chỉ huy.
        </p>
      </div>

      <div className="cc-grid-4">
        <div className="cc-kpi-card"><span>Trạm khả dụng</span><strong>{Object.values(stationAvail).filter(Boolean).length || stations.length}</strong><small>liên lạc hoạt động</small></div>
        <div className="cc-kpi-card"><span>Cụm được phân công</span><strong>{fmtVal(Number(coordination?.cluster_station_mappings ?? clusters?.station_mappings.length ?? 0), 0)}</strong><small>liên kết cụm ↔ trạm</small></div>
        <div className="cc-kpi-card"><span>Nhiệm vụ đang chạy</span><strong>{fmtVal(Number(coordination?.active_missions_count ?? 0), 0)}</strong><small>đã điều động UAV</small></div>
        <div className="cc-kpi-card"><span>Fallback / Phục hồi</span><strong>{fallbackActive ? 'Đang kích hoạt' : 'Ổn định'}</strong><small>{String(optimizerStatus?.fallback_reason ?? 'không có lỗi')}</small></div>
      </div>

      <div className="cc-grid-2">
        <div className="cc-card">
          <h3>Yêu cầu điều phối gần nhất ({recentReqs.length})</h3>
          <div className="cc-table-wrap">
            <table className="cc-table">
              <thead><tr><th>Mã</th><th>Cụm / Trạm</th><th>UAV</th><th>Trạng thái</th></tr></thead>
              <tbody>
                {recentReqs.slice(0, 12).map((r) => (
                  <tr key={String(r.request_id)}>
                    <td className="cc-mono">{String(r.request_id)}</td>
                    <td className="cc-mono">{String(r.cluster_id ?? '—')} / {String(r.assigned_station_id ?? r.responsible_station_id ?? '—')}</td>
                    <td className="cc-mono">{String(r.assigned_uav_id ?? '—')}</td>
                    <td>{tStatus(String(r.status ?? ''))}</td>
                  </tr>
                ))}
                {recentReqs.length === 0 && <tr><td colSpan={4} className="muted">Chưa có yêu cầu điều phối UAV trong phiên hiện tại.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>

        <div className="cc-card">
          <h3>Chỉ thị phối hợp giám sát ({directives.length})</h3>
          <div className="cc-table-wrap">
            <table className="cc-table">
              <thead><tr><th>Hành lang</th><th>Chỉ thị</th><th>Ưu tiên</th></tr></thead>
              <tbody>
                {directives.slice(0, 12).map((d, i) => (
                  <tr key={i}>
                    <td className="cc-mono">{String(d.corridor_id ?? d.target ?? '—')}</td>
                    <td>{String(d.directive_type ?? d.action ?? d.reason ?? '—')}</td>
                    <td>{tStatus(String(d.priority ?? 'NORMAL'))}</td>
                  </tr>
                ))}
                {directives.length === 0 && <tr><td colSpan={3} className="muted">Không có chỉ thị phối hợp hành lang đang hoạt động.</td></tr>}
              </tbody>
            </table>
          </div>
          {Object.keys(reqCounts).length > 0 && (
            <p className="muted" style={{ marginTop: 8, fontSize: 12 }}>
              Thống kê yêu cầu: {Object.entries(reqCounts).map(([k, v]) => `${tStatus(k)}: ${v}`).join(' · ')}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

export function StationsModule({
  stations,
  coordination,
  clusters,
  gis,
  devices,
}: {
  stations: Array<Record<string, unknown>>;
  coordination: Record<string, unknown> | null;
  clusters: ClusterSummaryPayload | null;
  gis: GisOverviewPayload | null;
  devices: Array<Record<string, unknown>>;
}) {
  const stationAvail = (coordination?.station_available ?? {}) as Record<string, boolean>;
  const cmdModes = (coordination?.station_command_modes ?? {}) as Record<string, string>;
  const fleetCaps = (coordination?.active_fleet_caps ?? {}) as Record<string, number>;

  const rows: Array<Record<string, unknown>> =
    stations.length > 0
      ? stations
      : (gis?.devices ?? [])
          .filter((d) => d.device_type.toUpperCase().includes('STATION') || d.legacy_subtype.toUpperCase().includes('STATION'))
          .map((d) => ({ station_id: d.device_id, device_id: d.device_id, operational_state: d.operational_state, lon: d.lon, lat: d.lat }));

  return (
    <div className="cc-module-page" data-screen="stations">
      <div className="cc-module-head">
        <div>
          <h2>Trạm gác khu vực</h2>
          <p>Quản lý hạ tầng trực tiếp, cụm phụ trách, tài nguyên UAV và chế độ điều phối cục bộ của từng trạm.</p>
        </div>
        <span className="cc-pill info">{rows.length} trạm gác</span>
      </div>

      <div className="cc-grid-2">
        {rows.map((s) => {
          const sid = String(s.station_id ?? s.device_id ?? '');
          const avail = stationAvail[sid] !== false;
          const assignedClusters = (clusters?.station_mappings ?? []).filter((m) => m.station_id === sid).map((m) => m.cluster_id);
          const managedCount = devices.filter((d) => d.parent_station_id === sid).length || (gis?.devices ?? []).filter((d) => d.station_id === sid).length;
          return (
            <div className="cc-card" key={sid}>
              <div className="cc-chart-head">
                <h3 className="cc-mono">{sid}</h3>
                <span className={`cc-pill ${avail ? 'ok' : 'bad'}`}>{avail ? 'Khả dụng' : 'Ngoại tuyến'}</span>
              </div>
              <dl className="details">
                <div><dt>Chế độ chỉ huy</dt><dd>{tStatus(cmdModes[sid] ?? 'NORMAL')}</dd></div>
                <div><dt>Thiết bị trực thuộc</dt><dd>{managedCount} thiết bị (liên kết trực tiếp)</dd></div>
                <div><dt>UAV sẵn sàng / Trần</dt><dd>{fmtVal(Number(s.available_uavs ?? s.idle_uavs ?? 0), 0)} / {fmtVal(fleetCaps[sid] ?? Number(s.total_uavs ?? 0), 0)}</dd></div>
                <div><dt>Nhiệm vụ đang chạy</dt><dd>{fmtVal(Number(s.active_missions ?? 0), 0)}</dd></div>
                <div><dt>Cụm phụ trách</dt><dd className="cc-mono">{assignedClusters.length ? assignedClusters.slice(0, 6).join(', ') : 'Chưa gán cụm'}</dd></div>
              </dl>
            </div>
          );
        })}
        {rows.length === 0 && (
          <div className="cc-card"><p className="muted">Bản đồ hiện hành chưa có trạm gác được đăng ký.</p></div>
        )}
      </div>
    </div>
  );
}

export function ClustersModule({
  clusters,
}: {
  clusters: ClusterSummaryPayload | null;
}) {
  const list = clusters?.clusters ?? [];
  const [q, setQ] = useState('');
  const filtered = list.filter((c) => !q.trim() || c.cluster_id.toLowerCase().includes(q.toLowerCase()) || c.responsible_stations.join(' ').toLowerCase().includes(q.toLowerCase()));

  return (
    <div className="cc-module-page" data-screen="clusters">
      <div className="cc-module-head">
        <div>
          <h2>Phân vùng &amp; Cụm điều phối</h2>
          <p>Dữ liệu thành viên cạnh/đèn và liên kết trạm lấy trực tiếp từ đồ thị điều phối gốc.</p>
        </div>
        <span className="cc-pill info">{clusters?.clusters_total ?? list.length} cụm</span>
      </div>

      <div className="cc-notice warn">
        Không có đa giác ranh giới hành chính/pháp lý trong gói bản đồ gốc (has_authoritative_polygons = false). Hệ thống chỉ hiển thị danh sách cạnh, đèn tín hiệu và trạm phụ trách thực tế — không tự dựng đa giác giả lập.
      </div>

      <div className="cc-toolbar-row">
        <input type="search" placeholder="Tìm mã cụm hoặc trạm phụ trách…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>

      <div className="cc-card">
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead>
              <tr><th>Mã cụm</th><th>Loại</th><th>Số cạnh</th><th>Đèn TLS</th><th>Trạm phụ trách</th><th>Cụm kề</th><th>Xe / Dừng</th></tr>
            </thead>
            <tbody>
              {filtered.slice(0, 80).map((c) => (
                <tr key={c.cluster_id}>
                  <td className="cc-mono">{c.cluster_id}</td>
                  <td>{c.kind === 'SIGNALIZED_CORRIDOR' ? 'Hành lang có đèn' : 'Thành phần liên thông'}</td>
                  <td>{fmtVal(c.edge_count, 0)}</td>
                  <td>{fmtVal(c.tls_count, 0)}</td>
                  <td className="cc-mono">{c.responsible_stations.length ? c.responsible_stations.join(', ') : '—'}</td>
                  <td className="cc-mono">{c.adjacent_clusters.length ? c.adjacent_clusters.slice(0, 4).join(', ') : '—'}</td>
                  <td>{c.traffic ? `${c.traffic.vehicle_count} / ${c.traffic.halting_count}` : '—'}</td>
                </tr>
              ))}
              {filtered.length === 0 && (
                <tr><td colSpan={7} className="muted">Chưa có dữ liệu cụm điều phối (khởi động mô phỏng để tải topology).</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function UavsModule({
  client,
  uavs,
  gis,
  stations,
  role,
  runId,
  mapRevision,
  sessionStatus,
  onFocusOnMap,
  onRefresh,
}: {
  client: SessionClient;
  uavs: UavStateV2[];
  gis: GisOverviewPayload | null;
  stations: Array<Record<string, unknown>>;
  role: string | null;
  runId: string | null;
  mapRevision: string | null;
  sessionStatus: string;
  onFocusOnMap: (uavId: string) => void;
  onRefresh: () => void;
}) {
  const canOperate = (role === 'OPERATOR' || role === 'ADMIN') && (sessionStatus === 'RUNNING' || sessionStatus === 'PAUSED');
  const [stationId, setStationId] = useState('');
  const [uavRole, setUavRole] = useState('SCOUT');
  const [missionId, setMissionId] = useState('');
  const [tx, setTx] = useState('0');
  const [ty, setTy] = useState('0');
  const [tz, setTz] = useState('35');
  const [loiterS, setLoiterS] = useState('15');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: 'ok' | 'bad'; text: string } | null>(null);

  const stationIds = stations.map((s) => String(s.station_id ?? s.device_id ?? '')).filter(Boolean);
  const effStation = stationId || stationIds[0] || '';
  const configuredUavs = (gis?.devices ?? []).filter((d) => `${d.device_type} ${d.legacy_subtype}`.toUpperCase().includes('UAV'));

  const dispatch = async () => {
    if (!effStation || !missionId.trim()) {
      setMsg({ tone: 'bad', text: 'Vui lòng chọn trạm gác và nhập mã nhiệm vụ.' });
      return;
    }
    setBusy(true);
    setMsg(null);
    try {
      const headers: Record<string, string> = {};
      if (runId) headers['X-Reflux-Expected-Run-Id'] = runId;
      if (mapRevision) headers['X-Reflux-Expected-Map-Revision'] = mapRevision;
      await client.requestJson('/api/v1/infrastructure/mission', {
        method: 'POST',
        expectedRunId: runId,
        headers,
        body: JSON.stringify({
          station_id: effStation,
          role: uavRole,
          mission_id: missionId.trim(),
          target_xyz_m: [Number(tx) || 0, Number(ty) || 0, Number(tz) || 35],
          loiter_s: Number(loiterS) || 15,
          auto_start: true,
        }),
      });
      setMsg({ tone: 'ok', text: `Đã điều động nhiệm vụ ${missionId.trim()} qua trạm ${effStation}.` });
      setMissionId('');
      onRefresh();
    } catch (err) {
      setMsg({ tone: 'bad', text: fmtErrorVi(err) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="cc-module-page" data-screen="uavs">
      <div className="cc-module-head">
        <div>
          <h2>Đội UAV</h2>
          <p>Trạng thái bay, năng lượng, nhiệm vụ và điều động UAV có thẩm quyền qua trạm gác phụ trách.</p>
        </div>
        <span className="cc-pill info">{uavs.length || configuredUavs.length} UAV</span>
      </div>

      {msg && <div className={`cc-notice ${msg.tone}`} role="status">{msg.text}</div>}

      <div className="cc-card">
        <h3>Điều động nhiệm vụ UAV (qua Trạm gác)</h3>
        <div className="cc-form-grid">
          <label className="cc-form-field">Trạm gác
            <select value={effStation} onChange={(e) => setStationId(e.target.value)} disabled={!canOperate}>
              {stationIds.length === 0 && <option value="">Chưa có trạm khả dụng</option>}
              {stationIds.map((sid) => <option key={sid} value={sid}>{sid}</option>)}
            </select>
          </label>
          <label className="cc-form-field">Vai trò UAV
            <select value={uavRole} onChange={(e) => setUavRole(e.target.value)} disabled={!canOperate}>
              <option value="SCOUT">UAV trinh sát</option>
              <option value="GUIDE">UAV hướng dẫn</option>
              <option value="SIGNAL">UAV điều tiết</option>
              <option value="COMMAND">UAV chỉ huy</option>
            </select>
          </label>
          <label className="cc-form-field">Mã nhiệm vụ
            <input type="text" value={missionId} onChange={(e) => setMissionId(e.target.value)} placeholder="mis-cc-001" disabled={!canOperate} />
          </label>
          <label className="cc-form-field">Tọa độ X / Y (m cục bộ)
            <div style={{ display: 'flex', gap: 6 }}>
              <input type="number" value={tx} onChange={(e) => setTx(e.target.value)} disabled={!canOperate} style={{ width: '50%' }} />
              <input type="number" value={ty} onChange={(e) => setTy(e.target.value)} disabled={!canOperate} style={{ width: '50%' }} />
            </div>
          </label>
          <label className="cc-form-field">Độ cao (m)
            <input type="number" value={tz} onChange={(e) => setTz(e.target.value)} disabled={!canOperate} />
          </label>
          <label className="cc-form-field">Thời gian quan sát (s)
            <input type="number" value={loiterS} onChange={(e) => setLoiterS(e.target.value)} disabled={!canOperate} />
          </label>
        </div>
        <button type="button" className="cc-btn-sm primary" disabled={busy || !canOperate || !effStation} onClick={() => void dispatch()}>
          Điều động nhiệm vụ
        </button>
      </div>

      <div className="cc-card">
        <h3>Danh sách đội UAV ({uavs.length > 0 ? 'Trực tiếp' : 'Cấu hình READY'})</h3>
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead>
              <tr><th>Mã UAV</th><th>Vai trò</th><th>Trạng thái</th><th>Pin</th><th>Độ cao (m)</th><th>Trạm</th><th>Nhiệm vụ</th><th>GIS</th></tr>
            </thead>
            <tbody>
              {uavs.length > 0
                ? uavs.map((u) => (
                    <tr key={u.uav_id}>
                      <td className="cc-mono">{u.uav_id}</td>
                      <td>{tUavRole(String(u.role))}</td>
                      <td>{tStatus(u.state)}</td>
                      <td>{fmtVal(Number(u.battery_pct ?? 0), 1)}%</td>
                      <td>{u.position ? fmtVal(u.position[2], 1) : '—'}</td>
                      <td className="cc-mono">{String(u.station_id ?? '—')}</td>
                      <td className="cc-mono">{u.mission_id ? String(u.mission_id) : '—'}</td>
                      <td>
                        <button type="button" className="cc-btn-sm" onClick={() => onFocusOnMap(u.uav_id)}>Vị trí</button>
                      </td>
                    </tr>
                  ))
                : configuredUavs.map((d) => (
                    <tr key={d.device_id}>
                      <td className="cc-mono">{d.device_id}</td>
                      <td>{tDeviceType(d.legacy_subtype || d.device_type)}</td>
                      <td>{tStatus(d.operational_state)}</td>
                      <td>—</td>
                      <td>—</td>
                      <td className="cc-mono">{d.station_id ?? '—'}</td>
                      <td>—</td>
                      <td>—</td>
                    </tr>
                  ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function InfrastructureModule({
  client,
  reconciliation,
  devices,
  gis,
  role,
  runId,
  mapRevision,
  sessionStatus,
  onRefresh,
}: {
  client: SessionClient;
  reconciliation: ReconciliationPayload | null;
  devices: Array<Record<string, unknown>>;
  gis: GisOverviewPayload | null;
  role: string | null;
  runId: string | null;
  mapRevision: string | null;
  sessionStatus: string;
  onRefresh: () => void;
}) {
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState('all');
  const [provFilter, setProvFilter] = useState('all');
  const [selectedDev, setSelectedDev] = useState<Record<string, unknown> | null>(null);
  const [extS, setExtS] = useState('5');
  const [vmsText, setVmsText] = useState('Giam toc do phia truoc');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: 'ok' | 'bad'; text: string } | null>(null);

  const canOperate = (role === 'OPERATOR' || role === 'ADMIN') && (sessionStatus === 'RUNNING' || sessionStatus === 'PAUSED');
  const rows: Array<Record<string, unknown>> =
    devices.length > 0
      ? devices
      : (gis?.devices ?? []).map((d) => ({
          device_id: d.device_id,
          device_type: d.device_type,
          operational_state: d.operational_state,
          parent_station_id: d.station_id,
          provenance: d.provenance,
          native_tls_id: null,
        }));

  const types = Array.from(new Set(rows.map((r) => String(r.device_type ?? '')))).sort();
  const provs = Array.from(new Set(rows.map((r) => String(r.provenance ?? '')))).sort();
  const filtered = rows.filter((r) => {
    if (typeFilter !== 'all' && String(r.device_type) !== typeFilter) return false;
    if (provFilter !== 'all' && String(r.provenance) !== provFilter) return false;
    if (search.trim() && !String(r.device_id ?? '').toLowerCase().includes(search.toLowerCase())) return false;
    return true;
  });

  const sendControl = async (kind: 'signal' | 'vms', deviceId: string) => {
    setBusy(true);
    setMsg(null);
    try {
      const headers: Record<string, string> = {};
      if (runId) headers['X-Reflux-Expected-Run-Id'] = runId;
      if (mapRevision) headers['X-Reflux-Expected-Map-Revision'] = mapRevision;
      const body =
        kind === 'signal'
          ? { device_id: deviceId, action_type: 'SIGNAL_EXTEND_GREEN', payload: { extension_s: Number(extS) || 5 } }
          : { device_id: deviceId, action_type: 'PUBLISH_ADVISORY', payload: { message: vmsText, compliance_rate: 0.5 } };
      const res = await client.requestJson<Record<string, unknown>>(`/api/v1/infrastructure/${kind}`, {
        method: 'POST',
        expectedRunId: runId,
        headers,
        body: JSON.stringify(body),
      });
      setMsg({ tone: res.status === 'EXECUTED' ? 'ok' : 'bad', text: `Lệnh ${kind.toUpperCase()} -> ${deviceId}: ${tStatus(String(res.status ?? 'UNKNOWN'))} (${String(res.reason ?? 'OK')}).` });
      onRefresh();
    } catch (err) {
      setMsg({ tone: 'bad', text: fmtErrorVi(err) });
    } finally {
      setBusy(false);
    }
  };

  const c = reconciliation?.counts;
  return (
    <div className="cc-module-page" data-screen="infrastructure">
      <div className="cc-module-head">
        <div>
          <h2>Quản lý hạ tầng &amp; Đối soát nguồn dữ liệu</h2>
          <p>Phân biệt rõ danh mục kịch bản, bộ điều khiển đèn native, overlay dẫn xuất và tổng sổ đăng ký vận hành thống nhất.</p>
        </div>
        <span className="cc-pill info">{c?.oc05_registry_total ?? rows.length} bản ghi vận hành</span>
      </div>

      {msg && <div className={`cc-notice ${msg.tone}`} role="status">{msg.text}</div>}

      <div className="cc-grid-4">
        <div className="cc-kpi-card">
          <span>Gói kịch bản (cấu hình)</span>
          <strong>{fmtVal(c?.scenario_devices, 0)}</strong>
          <small>gồm {fmtVal(c?.scenario_prebound_tls, 0)} đèn gắn sẵn</small>
        </div>
        <div className="cc-kpi-card">
          <span>Đèn TLS native (SUMO)</span>
          <strong>{fmtVal(c?.native_tls_controllers, 0)}</strong>
          <small>bổ sung {fmtVal(c?.unbound_native_tls_added, 0)} nút chưa gắn</small>
        </div>
        <div className="cc-kpi-card">
          <span>Overlay dẫn xuất / Studio</span>
          <strong>{fmtVal(c?.derived_overlays_total, 0)} / {fmtVal(c?.studio_config_only_overlays, 0)}</strong>
          <small>Studio chỉ là cấu hình</small>
        </div>
        <div className="cc-kpi-card">
          <span>Tổng sổ đăng ký hợp nhất</span>
          <strong>{fmtVal(c?.oc05_registry_total, 0)}</strong>
          <small>không trùng lặp TLS/UAV</small>
        </div>
      </div>

      <div className="cc-toolbar-row">
        <input type="search" placeholder="Tìm mã thiết bị…" value={search} onChange={(e) => setSearch(e.target.value)} />
        <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)} aria-label="Lọc loại thiết bị">
          <option value="all">Tất cả loại ({rows.length})</option>
          {types.map((t) => <option key={t} value={t}>{tDeviceType(t)}</option>)}
        </select>
        <select value={provFilter} onChange={(e) => setProvFilter(e.target.value)} aria-label="Lọc nguồn gốc">
          <option value="all">Mọi nguồn gốc</option>
          {provs.map((p) => <option key={p} value={p}>{tProvenance(p)}</option>)}
        </select>
      </div>

      <div className="cc-grid-2" style={{ gridTemplateColumns: selectedDev ? '1.6fr 1fr' : '1fr' }}>
        <div className="cc-card">
          <div className="cc-table-wrap">
            <table className="cc-table">
              <thead><tr><th>Mã thiết bị</th><th>Loại</th><th>Trạm</th><th>Trạng thái</th><th>Nguồn gốc</th></tr></thead>
              <tbody>
                {filtered.slice(0, 100).map((d) => {
                  const id = String(d.device_id);
                  return (
                    <tr
                      key={id}
                      className={`clickable${selectedDev?.device_id === id ? ' selected' : ''}`}
                      onClick={() => setSelectedDev(d)}
                    >
                      <td className="cc-mono">{id}</td>
                      <td>{tDeviceType(String(d.device_type))}</td>
                      <td className="cc-mono">{String(d.parent_station_id ?? '—')}</td>
                      <td>{tStatus(String(d.operational_state ?? ''))}</td>
                      <td>{tProvenance(String(d.provenance ?? ''))}</td>
                    </tr>
                  );
                })}
                {filtered.length === 0 && <tr><td colSpan={5} className="muted">Không có thiết bị phù hợp.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>

        {selectedDev && (
          <div className="cc-card">
            <div className="cc-chart-head">
              <h3 className="cc-mono">{String(selectedDev.device_id)}</h3>
              <button type="button" className="cc-btn-sm" onClick={() => setSelectedDev(null)}>Đóng</button>
            </div>
            <dl className="details">
              <div><dt>Loại thiết bị</dt><dd>{tDeviceType(String(selectedDev.device_type))}</dd></div>
              <div><dt>Trạng thái</dt><dd>{tStatus(String(selectedDev.operational_state ?? ''))}</dd></div>
              <div><dt>Trạm chủ quản</dt><dd className="cc-mono">{String(selectedDev.parent_station_id ?? '—')}</dd></div>
              <div><dt>Native TLS ID</dt><dd className="cc-mono">{String(selectedDev.native_tls_id ?? '—')}</dd></div>
              <div><dt>Nguồn gốc</dt><dd>{tProvenance(String(selectedDev.provenance ?? ''))}</dd></div>
            </dl>
            {selectedDev.device_type === 'FIXED_TRAFFIC_SIGNAL' && (
              <div style={{ marginTop: 10 }}>
                <label className="cc-form-field">Kéo dài pha xanh an toàn (giây)
                  <input type="number" min="1" max="30" value={extS} onChange={(e) => setExtS(e.target.value)} disabled={!canOperate} />
                </label>
                <button type="button" className="cc-btn-sm primary" style={{ marginTop: 6 }} disabled={busy || !canOperate} onClick={() => void sendControl('signal', String(selectedDev.device_id))}>
                  Gửi lệnh tín hiệu an toàn
                </button>
              </div>
            )}
            {selectedDev.device_type === 'VARIABLE_MESSAGE_SIGN' && (
              <div style={{ marginTop: 10 }}>
                <label className="cc-form-field">Nội dung khuyến cáo VMS
                  <input type="text" value={vmsText} onChange={(e) => setVmsText(e.target.value)} disabled={!canOperate} />
                </label>
                <button type="button" className="cc-btn-sm primary" style={{ marginTop: 6 }} disabled={busy || !canOperate} onClick={() => void sendControl('vms', String(selectedDev.device_id))}>
                  Phát khuyến cáo VMS
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
