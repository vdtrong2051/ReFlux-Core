/**
 * OC-06D Scenario Studio & Operational Event Manager panels.
 * Uses ReFlux shared design system (zero ASCII/emoji icons, zero dev-stage labels in UI).
 */

import { useCallback, useEffect, useState } from 'react';
import type { ClientSnapshotState, SessionClient } from '../../../../../shared/ui/sessionClient';
import { Icon } from '../../../../../shared/ui/icons';
import { ConfirmDialog, EmptyState, StatusPill } from '../../../../../shared/ui/components';
import {
  EVENT_CASE_LABELS,
  EVENT_MECHANISM_VI,
  OPTIMIZER_MODE_LABELS,
  fmtActionSummaryVi,
  fmtDurationVi,
  tDeviceType,
  tEventKind,
  tStatus,
} from '../../../../../shared/ui/i18n';
import type { CatalogMapItem, ScenarioInfo } from '../types';

export interface UserScenarioDoc {
  scenario_id: string;
  source: 'BUILTIN' | 'USER';
  name: string;
  description?: string;
  map_key: string;
  native_revision: string;
  profile: string | null;
  seed: number;
  optimizer_mode: string;
  coordination_mode?: string;
  duration_s?: number | null;
  config_hash?: string;
  events: Array<Record<string, unknown>>;
}

export interface EventCapability {
  label_vi: string;
  support: 'SUPPORTED' | 'PARTIAL';
  mechanism: string;
  requires_targets: boolean;
  target_kinds: string[];
}

export interface ManagedEventItem {
  event_id: string;
  run_id: string | null;
  name: string;
  category: string;
  targets: string[];
  activate_s: number;
  restore_s: number | null;
  immediate: boolean;
  severity: string;
  speed_mps: number | null;
  status: string;
  support_level: string;
  reason: string;
  readback: Record<string, unknown>;
}

export interface MapObjectCandidate {
  kind: string;
  id: string;
  edge_id?: string;
  subtype?: string;
  length_m?: number;
  geo: [number, number, number] | null;
}

const EV_STATUS_VI: Record<string, string> = {
  DRAFT: 'Nháp',
  SCHEDULED: 'Đã lên lịch',
  ACTIVATED: 'Đã kích hoạt',
  ACTIVE: 'Đang diễn ra',
  RESTORING: 'Đang khôi phục',
  RESTORED: 'Đã khôi phục',
  CANCELLED: 'Đã hủy',
  REJECTED: 'Bị từ chối',
  FAILED: 'Thất bại',
  RESTORE_FAILED: 'Lỗi khôi phục',
};

function evTone(st: string): 'ok' | 'warn' | 'danger' | 'info' | 'neutral' {
  if (st === 'ACTIVE') return 'warn';
  if (st === 'RESTORED') return 'ok';
  if (st === 'FAILED' || st === 'REJECTED') return 'danger';
  if (st === 'SCHEDULED') return 'info';
  return 'neutral';
}

export function ScenarioStudioScreen({
  client,
  maps,
  selectedMapKey,
  selectedProfile,
  optimizerMode,
  activeStatus,
  canSwitch,
  canOperate,
  switching,
  onChangeMap,
  onChangeProfile,
  onChangeOptimizerMode,
  onApply,
  onApplySavedScenario,
}: {
  client: SessionClient;
  maps: CatalogMapItem[];
  selectedMapKey: string;
  selectedProfile: string;
  optimizerMode: string;
  activeStatus: string;
  canSwitch: boolean;
  canOperate: boolean;
  switching: boolean;
  onChangeMap: (k: string) => void;
  onChangeProfile: (p: string) => void;
  onChangeOptimizerMode: (m: string) => void;
  onApply: () => void;
  onApplySavedScenario: (scenarioId: string, mapKey: string, profile: string | null, optMode: string) => void;
}) {
  const [userScenarios, setUserScenarios] = useState<UserScenarioDoc[]>([]);
  const [name, setName] = useState('');
  const [coordMode, setCoordMode] = useState('ENABLED');
  const [durationS, setDurationS] = useState('600');
  const [feedback, setFeedback] = useState<{ tone: 'ok' | 'danger' | 'info'; text: string } | null>(null);
  const [confirmApply, setConfirmApply] = useState(false);
  const [pendingScenario, setPendingScenario] = useState<UserScenarioDoc | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState('');

  const item = maps.find((m) => m.map_key === selectedMapKey) ?? maps[0];
  const profMeta = item?.profiles.find((p) => p.id === selectedProfile);
  const optInfo = OPTIMIZER_MODE_LABELS['vi-VN'][optimizerMode];
  const demandProfiles = (item?.profiles ?? []).filter((p) => p.kind === 'demand');
  const eventProfiles = (item?.profiles ?? []).filter((p) => p.kind === 'event_arm');

  const refreshList = useCallback(async () => {
    try {
      const r = await client.requestJson<{ user: UserScenarioDoc[] }>('/api/v1/scenarios');
      setUserScenarios(r.user ?? []);
    } catch {
      // keep existing
    }
  }, [client]);

  useEffect(() => {
    void refreshList();
  }, [refreshList]);

  const buildPayload = () => ({
    name: name.trim() || `Kịch bản ${selectedMapKey.toUpperCase()} (${selectedProfile || 'cơ bản'})`,
    map_key: selectedMapKey,
    native_revision: item?.native_revision,
    profile: selectedProfile || null,
    seed: profMeta?.seed ?? 101,
    optimizer_mode: optimizerMode,
    coordination_mode: coordMode,
    duration_s: durationS ? Number(durationS) : null,
    events: [],
  });

  const handleValidate = async () => {
    setFeedback(null);
    try {
      const r = await client.requestJson<{ valid: boolean; scenario: UserScenarioDoc }>('/api/v1/scenarios/validate', {
        method: 'POST',
        body: JSON.stringify(buildPayload()),
      });
      setFeedback({ tone: 'ok', text: `Cấu hình hợp lệ. Mã băm cấu hình: ${(r.scenario.config_hash ?? '').slice(0, 12)}` });
    } catch (e) {
      setFeedback({ tone: 'danger', text: `Cấu hình không hợp lệ: ${String(e)}` });
    }
  };

  const handleSave = async () => {
    setFeedback(null);
    try {
      const saved = await client.requestJson<UserScenarioDoc>('/api/v1/scenarios', {
        method: 'POST',
        body: JSON.stringify(buildPayload()),
      });
      setFeedback({ tone: 'ok', text: `Đã lưu kịch bản tùy chỉnh: ${saved.name}` });
      setName('');
      await refreshList();
    } catch (e) {
      setFeedback({ tone: 'danger', text: `Không lưu được kịch bản: ${String(e)}` });
    }
  };

  const handleDuplicate = async (sid: string) => {
    try {
      await client.requestJson(`/api/v1/scenarios/${encodeURIComponent(sid)}/duplicate`, { method: 'POST', body: '{}' });
      await refreshList();
      setFeedback({ tone: 'info', text: 'Đã nhân bản kịch bản tùy chỉnh.' });
    } catch (e) {
      setFeedback({ tone: 'danger', text: String(e) });
    }
  };

  const handleDelete = async (sid: string) => {
    try {
      await client.requestJson(`/api/v1/scenarios/${encodeURIComponent(sid)}`, { method: 'DELETE' });
      await refreshList();
      setFeedback({ tone: 'info', text: 'Đã xóa kịch bản tùy chỉnh.' });
    } catch (e) {
      setFeedback({ tone: 'danger', text: String(e) });
    }
  };

  const handleRenameSubmit = async (sid: string) => {
    const trimmed = renameText.trim();
    if (!trimmed) {
      setRenamingId(null);
      return;
    }
    try {
      await client.requestJson(`/api/v1/scenarios/${encodeURIComponent(sid)}/rename`, {
        method: 'POST',
        body: JSON.stringify({ name: trimmed }),
      });
      setRenamingId(null);
      setRenameText('');
      await refreshList();
      setFeedback({ tone: 'ok', text: `Đã đổi tên kịch bản thành: ${trimmed}` });
    } catch (e) {
      setFeedback({ tone: 'danger', text: String(e) });
    }
  };

  const requestApply = (saved?: UserScenarioDoc) => {
    if (activeStatus === 'RUNNING' || activeStatus === 'PAUSED') {
      setPendingScenario(saved ?? null);
      setConfirmApply(true);
    } else if (saved) {
      onApplySavedScenario(saved.scenario_id, saved.map_key, saved.profile, saved.optimizer_mode);
    } else {
      onApply();
    }
  };

  return (
    <div className="rf-page" data-screen="setup">
      <div className="rf-page-head">
        <div>
          <h2>Xưởng kịch bản mô phỏng</h2>
          <p>Quản lý cấu hình kịch bản tùy chỉnh tách biệt hoàn toàn khỏi kịch bản gốc bất biến.</p>
        </div>
        <StatusPill tone="info" label="Cấu hình gốc được bảo toàn" />
      </div>

      {feedback && (
        <div
          className="rf-card"
          style={{
            marginBottom: 12,
            borderColor: feedback.tone === 'ok' ? 'var(--rf-ok-border)' : feedback.tone === 'danger' ? 'var(--rf-danger-border)' : 'var(--rf-primary-border)',
            background: feedback.tone === 'ok' ? 'var(--rf-ok-soft)' : feedback.tone === 'danger' ? 'var(--rf-danger-soft)' : 'var(--rf-primary-soft)',
          }}
        >
          {feedback.text}
        </div>
      )}

      <div className="rf-grid-2" style={{ marginBottom: 14 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="rf-card">
            <h3>Cấu hình phiên mô phỏng</h3>
            <div className="rf-field">
              <label htmlFor="studio-name">Tên kịch bản tùy chỉnh</label>
              <input id="studio-name" placeholder="Ví dụ: Cao điểm buổi sáng có sự cố" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="rf-field">
              <label htmlFor="setup-map">Khu vực mô phỏng</label>
              <select id="setup-map" value={selectedMapKey} onChange={(e) => onChangeMap(e.target.value)}>
                {maps.map((m) => (
                  <option key={m.map_key} value={m.map_key}>{m.map_key.toUpperCase()} — {m.title}</option>
                ))}
              </select>
            </div>
            <div className="rf-field">
              <label htmlFor="setup-profile">Hồ sơ giao thông</label>
              <select id="setup-profile" value={selectedProfile} onChange={(e) => onChangeProfile(e.target.value)}>
                <option value="">Kiểm tra hạ tầng cơ bản (chỉ xe thăm dò)</option>
                {demandProfiles.length > 0 && (
                  <optgroup label="Lưu lượng tiêu chuẩn">
                    {demandProfiles.map((p) => (
                      <option key={p.id} value={p.id}>{p.label} {p.vehicles ? `(${p.vehicles} xe)` : ''}</option>
                    ))}
                  </optgroup>
                )}
                {eventProfiles.length > 0 && (
                  <optgroup label="Kịch bản sự kiện gốc">
                    {eventProfiles.map((p) => (
                      <option key={p.id} value={p.id}>{p.label}</option>
                    ))}
                  </optgroup>
                )}
              </select>
            </div>
            <div className="rf-grid-2">
              <div className="rf-field">
                <label htmlFor="setup-opt">Chế độ tối ưu giao thông</label>
                <select id="setup-opt" value={optimizerMode} onChange={(e) => onChangeOptimizerMode(e.target.value)}>
                  {Object.entries(OPTIMIZER_MODE_LABELS['vi-VN']).map(([k, v]) => (
                    <option key={k} value={k}>{v.label}</option>
                  ))}
                </select>
              </div>
              <div className="rf-field">
                <label htmlFor="setup-coord">Điều phối hạ tầng &amp; UAV</label>
                <select id="setup-coord" value={coordMode} onChange={(e) => setCoordMode(e.target.value)}>
                  <option value="ENABLED">Bật điều phối đầy đủ</option>
                  <option value="LOCAL_ONLY">Chỉ điều phối cục bộ</option>
                  <option value="DISABLED">Tắt điều phối UAV</option>
                </select>
              </div>
            </div>
            <div className="rf-field">
              <label htmlFor="setup-dur">Thời lượng tham khảo (giây)</label>
              <input id="setup-dur" type="number" min={10} max={7200} value={durationS} onChange={(e) => setDurationS(e.target.value)} />
            </div>
            {optInfo && <div className="rf-meta" style={{ marginBottom: 10 }}>{optInfo.desc}</div>}
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button className="rf-btn" onClick={() => void handleValidate()}>Kiểm tra cấu hình</button>
              <button className="rf-btn" disabled={!canOperate} onClick={() => void handleSave()}>Lưu bản tùy chỉnh</button>
              <button className="rf-btn primary" disabled={!canSwitch || switching || !item?.scene_available} onClick={() => requestApply()}>
                {switching ? 'Đang chuyển khu vực…' : 'Áp dụng và khởi tạo'}
              </button>
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="rf-card">
            <h3>Kiểm tra trước khi chạy</h3>
            {item ? (
              <dl className="rf-kv">
                <dt>Khu vực</dt><dd>{item.title}</dd>
                <dt>Bộ điều khiển đèn</dt><dd>{item.signal_controllers_count.toLocaleString('vi-VN')} bộ</dd>
                <dt>Đầu đèn tín hiệu</dt><dd>{item.signal_heads_count.toLocaleString('vi-VN')} đầu đèn</dd>
                <dt>Thiết bị cấu hình</dt><dd>{item.device_count.toLocaleString('vi-VN')} thiết bị</dd>
                <dt>Seed ngẫu nhiên</dt><dd>{profMeta?.seed ?? 101} (đã khóa)</dd>
                <dt>Đồ thị điều phối</dt><dd>{item.has_coordination ? 'Có hỗ trợ' : 'Chưa hỗ trợ'}</dd>
              </dl>
            ) : (
              <EmptyState title="Chưa chọn khu vực" />
            )}
          </div>

          <div className="rf-card">
            <h3>Kịch bản tùy chỉnh đã lưu ({userScenarios.length})</h3>
            {userScenarios.length === 0 ? (
              <EmptyState title="Chưa có kịch bản tùy chỉnh" description="Tạo cấu hình bên trái và bấm Lưu bản tùy chỉnh để tái sử dụng." />
            ) : (
              <div className="rf-table-wrap">
                <table className="rf-table">
                  <thead>
                    <tr><th>Tên</th><th>Bản đồ</th><th>Hồ sơ</th><th>Thao tác</th></tr>
                  </thead>
                  <tbody>
                    {userScenarios.map((u) => (
                      <tr key={u.scenario_id}>
                        <td>
                          {renamingId === u.scenario_id ? (
                            <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
                              <input
                                className="rf-select"
                                style={{ height: 24, flex: 1, minWidth: 100 }}
                                value={renameText}
                                onChange={(e) => setRenameText(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter') void handleRenameSubmit(u.scenario_id);
                                  if (e.key === 'Escape') setRenamingId(null);
                                }}
                                autoFocus
                              />
                              <button className="rf-btn primary" style={{ height: 24 }} onClick={() => void handleRenameSubmit(u.scenario_id)}>Lưu</button>
                            </div>
                          ) : (
                            <>
                              <strong>{u.name}</strong>
                              <div className="rf-u-mono rf-u-muted">{(u.config_hash ?? '').slice(0, 10)}</div>
                            </>
                          )}
                        </td>
                        <td>{u.map_key.toUpperCase()}</td>
                        <td>{u.profile ?? 'Cơ bản'}</td>
                        <td style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                          <button
                            className="rf-btn"
                            onClick={() => {
                              onChangeMap(u.map_key);
                              onChangeProfile(u.profile ?? '');
                              onChangeOptimizerMode(u.optimizer_mode);
                              setCoordMode(u.coordination_mode ?? 'ENABLED');
                              if (u.duration_s) setDurationS(String(u.duration_s));
                              setName(u.name);
                              setFeedback({ tone: 'info', text: `Đã nạp kịch bản: ${u.name}` });
                            }}
                          >
                            Nạp
                          </button>
                          <button
                            className="rf-btn primary"
                            disabled={!canSwitch || switching}
                            onClick={() => requestApply(u)}
                          >
                            Chạy
                          </button>
                          <button
                            className="rf-btn"
                            disabled={!canOperate}
                            onClick={() => {
                              setRenamingId(u.scenario_id);
                              setRenameText(u.name);
                            }}
                          >
                            Đổi tên
                          </button>
                          <button className="rf-btn" disabled={!canOperate} onClick={() => void handleDuplicate(u.scenario_id)}>Nhân bản</button>
                          <button className="rf-btn danger" disabled={!canOperate} onClick={() => void handleDelete(u.scenario_id)}>Xóa</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={confirmApply}
        title="Thay thế phiên mô phỏng đang chạy?"
        message="Áp dụng cấu hình mới sẽ dừng phiên mô phỏng hiện tại và khởi tạo lại khu vực đã chọn. Dữ liệu phiên cũ sẽ được đóng an toàn."
        confirmLabel="Xác nhận khởi tạo mới"
        cancelLabel="Giữ phiên hiện tại"
        danger
        onConfirm={() => {
          const ps = pendingScenario;
          setConfirmApply(false);
          setPendingScenario(null);
          if (ps) onApplySavedScenario(ps.scenario_id, ps.map_key, ps.profile, ps.optimizer_mode);
          else onApply();
        }}
        onCancel={() => { setConfirmApply(false); setPendingScenario(null); }}
      />
    </div>
  );
}

export function EventManagerStudioScreen({
  client,
  scenario,
  snap,
  canOperate,
  onPreviewGeo,
  onEventMarkersChange,
}: {
  client: SessionClient;
  scenario: ScenarioInfo | null;
  snap: ClientSnapshotState;
  canOperate: boolean;
  onPreviewGeo: (geo: [number, number, number], label: string) => void;
  onEventMarkersChange?: (items: Array<{ id: string; label: string; status: string; geo: [number, number, number] }>) => void;
}) {
  const [caps, setCaps] = useState<Record<string, EventCapability>>({});
  const [managed, setManaged] = useState<ManagedEventItem[]>([]);
  const [audit, setAudit] = useState<Array<Record<string, unknown>>>([]);
  const [category, setCategory] = useState('traffic_incident');
  const [evName, setEvName] = useState('');
  const [targets, setTargets] = useState<string[]>([]);
  const [targetGeoMap, setTargetGeoMap] = useState<Record<string, [number, number, number]>>({});
  const [searchQ, setSearchQ] = useState('');
  const [searchKind, setSearchKind] = useState<'all' | 'lane' | 'edge' | 'junction' | 'corridor' | 'device'>('lane');
  const [candidates, setCandidates] = useState<MapObjectCandidate[]>([]);
  const [immediate, setImmediate] = useState(true);
  const [activateS, setActivateS] = useState('30');
  const [restoreS, setRestoreS] = useState('120');
  const [speedCap, setSpeedCap] = useState('3.0');
  const [severity, setSeverity] = useState('MEDIUM');
  const [priorityMode, setPriorityMode] = useState<'GREEN_EXTENSION' | 'REQUEST_ONLY'>('GREEN_EXTENSION');
  const [windLimit, setWindLimit] = useState('12');
  const [visibilityM, setVisibilityM] = useState('500');
  const [uavGrounded, setUavGrounded] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [overlays, setOverlays] = useState<Array<{ overlay_id: string; device_type: string; label: string; target_id: string; provenance: string }>>([]);
  const [ovlType, setOvlType] = useState('FIXED_CAMERA');
  const [msg, setMsg] = useState<{ tone: 'ok' | 'danger'; text: string } | null>(null);

  const refreshEvents = useCallback(async () => {
    try {
      const [capR, mR, ovlR] = await Promise.all([
        client.requestJson<{ categories: Record<string, EventCapability> }>('/api/v1/events/capabilities'),
        client.requestJson<{ events: ManagedEventItem[]; audit: Array<Record<string, unknown>> }>('/api/v1/events/managed'),
        client.requestJson<{ devices: Array<{ overlay_id: string; device_type: string; label: string; target_id: string; provenance: string }> }>('/api/v1/map/overlays'),
      ]);
      setCaps(capR.categories ?? {});
      const evList = mR.events ?? [];
      setManaged(evList);
      setAudit(mR.audit ?? []);
      setOverlays(ovlR.devices ?? []);
      if (onEventMarkersChange) {
        const markers = evList
          .filter((ev) => ['SCHEDULED', 'ACTIVE', 'RESTORED'].includes(ev.status))
          .map((ev) => {
            const geo = ev.targets.map((t) => targetGeoMap[t]).find(Boolean);
            return geo ? { id: ev.event_id, label: ev.name, status: ev.status, geo } : null;
          })
          .filter((x): x is { id: string; label: string; status: string; geo: [number, number, number] } => x !== null);
        onEventMarkersChange(markers);
      }
    } catch {
      // ignore offline
    }
  }, [client, onEventMarkersChange, targetGeoMap]);

  useEffect(() => {
    void refreshEvents();
    const id = window.setInterval(() => void refreshEvents(), 2500);
    return () => window.clearInterval(id);
  }, [refreshEvents]);

  const handleSearch = async () => {
    try {
      const r = await client.requestJson<{ items: MapObjectCandidate[] }>(
        `/api/v1/map/objects?kind=${searchKind}&q=${encodeURIComponent(searchQ)}&limit=12`,
      );
      setCandidates(r.items ?? []);
    } catch {
      setCandidates([]);
    }
  };

  const handleSubmit = async () => {
    setMsg(null);
    try {
      const body: Record<string, unknown> = {
        name: evName.trim() || caps[category]?.label_vi || category,
        category,
        targets,
        immediate,
        activate_s: immediate ? 0 : Number(activateS),
        restore_s: restoreS ? Number(restoreS) : null,
        speed_mps: ['construction', 'traffic_incident', 'flooding', 'special_event'].includes(category) ? Number(speedCap) : null,
        severity,
      };
      if (category === 'emergency_vehicle') {
        body.vehicle_classes = ['emergency'];
        body.priority_mode = priorityMode;
      } else if (category === 'adverse_weather') {
        body.wind_limit_mps = Number(windLimit);
        body.visibility_m = Number(visibilityM);
        body.uav_grounded = uavGrounded;
      }
      const res = await client.requestJson<ManagedEventItem>('/api/v1/events/managed', {
        method: 'POST',
        body: JSON.stringify(body),
        expectedRunId: snap.runId,
      });
      setMsg({ tone: res.status === 'FAILED' ? 'danger' : 'ok', text: `Sự kiện ${res.name}: ${EV_STATUS_VI[res.status] ?? res.status}` });
      await refreshEvents();
    } catch (e) {
      setMsg({ tone: 'danger', text: `Không tạo được sự kiện: ${String(e)}` });
    }
  };

  const handleRestore = async (eid: string) => {
    setMsg(null);
    try {
      const res = await client.requestJson<ManagedEventItem>(`/api/v1/events/managed/${encodeURIComponent(eid)}/restore`, {
        method: 'POST',
      });
      setMsg({ tone: 'ok', text: `Đã cập nhật: ${EV_STATUS_VI[res.status] ?? res.status}` });
      await refreshEvents();
    } catch (e) {
      setMsg({ tone: 'danger', text: `Không khôi phục được: ${String(e)}` });
    }
  };

  const plan = scenario?.event_plan;
  const notice = scenario?.road_notice ?? (snap.observation?.road_notice as Record<string, unknown> | undefined);
  const caseKey = String(plan?.case ?? notice?.case ?? '');
  const caseInfo = EVENT_CASE_LABELS['vi-VN'][caseKey];
  const phase = String(notice?.phase ?? (scenario?.event_arm === 'event' ? 'WAITING' : 'NONE'));
  const affectedLanes = Array.isArray(plan?.affected_lanes) ? (plan?.affected_lanes as string[]) : [];
  const capSel = caps[category];
  const currentRunId = snap.runId;
  const runEvents = snap.reliableEvents
    .filter((e) => {
      const er = (e.payload as Record<string, unknown>)?.session
        ? ((e.payload as Record<string, unknown>).session as Record<string, unknown>)?.run_id
        : (e.payload as Record<string, unknown>)?.run_id ?? null;
      return !currentRunId || !er || er === currentRunId;
    })
    .slice(-15)
    .reverse();

  const previousRunEvents = snap.reliableEvents
    .filter((e) => {
      const er = (e.payload as Record<string, unknown>)?.session
        ? ((e.payload as Record<string, unknown>).session as Record<string, unknown>)?.run_id
        : (e.payload as Record<string, unknown>)?.run_id ?? null;
      return Boolean(currentRunId && er && er !== currentRunId);
    })
    .slice(-15)
    .reverse();

  const handleAddOverlay = async (c: MapObjectCandidate) => {
    if (!c.geo) {
      setMsg({ tone: 'danger', text: 'Đối tượng chưa có tọa độ để đặt lớp phủ mô phỏng.' });
      return;
    }
    try {
      await client.requestJson('/api/v1/map/overlays', {
        method: 'POST',
        body: JSON.stringify({
          map_key: scenario?.map_key || 'm01',
          device_type: ovlType,
          target_id: c.id,
          label: `${tDeviceType(ovlType)} — ${c.id}`,
          geo: c.geo,
        }),
      });
      setMsg({ tone: 'ok', text: `Đã lưu cấu hình lớp phủ ${tDeviceType(ovlType)} (không sửa bản đồ gốc).` });
      await refreshEvents();
    } catch (e) {
      setMsg({ tone: 'danger', text: `Không lưu được lớp phủ: ${String(e)}` });
    }
  };

  return (
    <div className="rf-page" data-screen="events">
      <div className="rf-page-head">
        <div>
          <h2>Quản lý sự kiện vận hành</h2>
          <p>Lên lịch, kích hoạt trực tiếp, kiểm tra readback và khôi phục an toàn trên đồng hồ mô phỏng duy nhất.</p>
        </div>
        <StatusPill tone={phase === 'ACTIVE' ? 'warn' : phase === 'RESTORED' ? 'ok' : 'neutral'} label={`Kịch bản: ${tStatus(phase)}`} />
      </div>

      {msg && (
        <div
          className="rf-card"
          style={{
            marginBottom: 12,
            borderColor: msg.tone === 'ok' ? 'var(--rf-ok-border)' : 'var(--rf-danger-border)',
            background: msg.tone === 'ok' ? 'var(--rf-ok-soft)' : 'var(--rf-danger-soft)',
          }}
        >
          {msg.text}
        </div>
      )}

      {/* Scenario Built-in Event + Operational Injection Grid */}
      <div className="rf-grid-2" style={{ marginBottom: 14 }}>
        <div className="rf-card">
          <h3>Tạo sự kiện vận hành mới</h3>
          <div className="rf-grid-2">
            <div className="rf-field">
              <label htmlFor="ev-cat">Loại sự kiện</label>
              <select id="ev-cat" value={category} onChange={(e) => setCategory(e.target.value)}>
                {Object.entries(caps).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v.label_vi} ({v.support === 'SUPPORTED' ? 'Đầy đủ' : 'Một phần'})
                  </option>
                ))}
              </select>
            </div>
            <div className="rf-field">
              <label htmlFor="ev-sev">Mức độ</label>
              <select id="ev-sev" value={severity} onChange={(e) => setSeverity(e.target.value)}>
                <option value="LOW">Thấp</option>
                <option value="MEDIUM">Trung bình</option>
                <option value="HIGH">Cao</option>
                <option value="CRITICAL">Nghiêm trọng</option>
              </select>
            </div>
          </div>
          {capSel && (
            <div className="rf-meta" style={{ marginBottom: 8 }}>
              <span className={`rf-tag ${capSel.support === 'SUPPORTED' ? 'ok' : 'amber'}`}>
                {capSel.support === 'SUPPORTED' ? 'Hỗ trợ thực thi trực tiếp' : 'Hỗ trợ một phần'}
              </span>
              {EVENT_MECHANISM_VI[category] ?? capSel.mechanism}
            </div>
          )}
          <div className="rf-field">
            <label htmlFor="ev-name">Tên sự kiện</label>
            <input id="ev-name" placeholder="Ví dụ: Giảm tốc tạm thời đoạn cầu" value={evName} onChange={(e) => setEvName(e.target.value)} />
          </div>

          {/* Spatial Object Picker */}
          <div className="rf-field">
            <label>Chọn đối tượng trên bản đồ (làn / đoạn / thiết bị)</label>
            <div style={{ display: 'flex', gap: 6 }}>
              <select className="rf-select" value={searchKind} onChange={(e) => setSearchKind(e.target.value as 'all' | 'lane' | 'edge' | 'junction' | 'corridor' | 'device')}>
                <option value="lane">Làn</option>
                <option value="edge">Đoạn</option>
                <option value="junction">Nút giao</option>
                <option value="corridor">Hành lang</option>
                <option value="device">Thiết bị</option>
              </select>
              <input className="rf-select" style={{ flex: 1 }} placeholder="Nhập mã đối tượng..." value={searchQ} onChange={(e) => setSearchQ(e.target.value)} />
              <button className="rf-btn" onClick={() => void handleSearch()}>Tìm</button>
            </div>
            {candidates.length > 0 && (
              <div style={{ marginTop: 6, maxHeight: 110, overflowY: 'auto', border: '1px solid var(--rf-border-soft)', borderRadius: 4, padding: 4 }}>
                {candidates.map((c) => (
                  <div key={c.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '2px 4px', fontSize: 11.5 }}>
                    <span className="rf-u-mono">{c.id}</span>
                    <div style={{ display: 'flex', gap: 4 }}>
                      {c.geo && <button className="rf-btn" style={{ height: 22 }} onClick={() => onPreviewGeo(c.geo!, c.id)}>Xem trước</button>}
                      <button
                        className="rf-btn"
                        style={{ height: 22 }}
                        onClick={() => {
                          setTargets((prev) => (prev.includes(c.id) ? prev : [...prev, c.id]));
                          if (c.geo) setTargetGeoMap((m) => ({ ...m, [c.id]: c.geo! }));
                        }}
                      >
                        Chọn
                      </button>
                      {c.geo && canOperate && (
                        <button className="rf-btn" style={{ height: 22 }} onClick={() => void handleAddOverlay(c)}>
                          Đặt lớp phủ
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
            {targets.length > 0 && (
              <div style={{ marginTop: 6 }}>
                {targets.map((t) => (
                  <span key={t} className="rf-tag blue rf-u-mono" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                    {t}
                    <button
                      type="button"
                      aria-label={`Bỏ chọn ${t}`}
                      style={{ border: 0, background: 'none', cursor: 'pointer', padding: 0, display: 'inline-flex', alignItems: 'center', color: 'inherit' }}
                      onClick={() => setTargets((p) => p.filter((x) => x !== t))}
                    >
                      <Icon name="close" size={11} />
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>

          <div className="rf-grid-2">
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, marginBottom: 8 }}>
              <input type="checkbox" checked={immediate} onChange={(e) => setImmediate(e.target.checked)} />
              Kích hoạt ngay lập tức
            </label>
            <div className="rf-field">
              <label htmlFor="ev-spd">Giới hạn tốc độ (m/s)</label>
              <input id="ev-spd" type="number" step="0.5" min="0.2" max="30" value={speedCap} onChange={(e) => setSpeedCap(e.target.value)} />
            </div>
          </div>
          {!immediate && (
            <div className="rf-grid-2">
              <div className="rf-field"><label>Kích hoạt tại (giây)</label><input type="number" value={activateS} onChange={(e) => setActivateS(e.target.value)} /></div>
              <div className="rf-field"><label>Khôi phục tại (giây)</label><input type="number" value={restoreS} onChange={(e) => setRestoreS(e.target.value)} /></div>
            </div>
          )}
          {category === 'emergency_vehicle' && (
            <div className="rf-field">
              <label htmlFor="ev-pmode">Chế độ ưu tiên đèn tín hiệu</label>
              <select id="ev-pmode" value={priorityMode} onChange={(e) => setPriorityMode(e.target.value as 'GREEN_EXTENSION' | 'REQUEST_ONLY')}>
                <option value="GREEN_EXTENSION">{tStatus('GREEN_EXTENSION')}</option>
                <option value="REQUEST_ONLY">{tStatus('REQUEST_ONLY')}</option>
              </select>
            </div>
          )}
          {category === 'adverse_weather' && (
            <div className="rf-grid-2">
              <div className="rf-field"><label>Ngưỡng gió (m/s)</label><input type="number" value={windLimit} onChange={(e) => setWindLimit(e.target.value)} /></div>
              <div className="rf-field"><label>Tầm nhìn (m)</label><input type="number" value={visibilityM} onChange={(e) => setVisibilityM(e.target.value)} /></div>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, marginBottom: 8 }}>
                <input type="checkbox" checked={uavGrounded} onChange={(e) => setUavGrounded(e.target.checked)} />
                Tạm dừng cất cánh UAV
              </label>
            </div>
          )}
          <button className="rf-btn primary" disabled={!canOperate || !snap.runId} onClick={() => void handleSubmit()}>
            Thực thi / Lên lịch sự kiện
          </button>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="rf-card">
            <h3>Sự kiện theo kịch bản gốc</h3>
            {plan ? (
              <dl className="rf-kv">
                <dt>Tên sự kiện</dt><dd>{caseInfo?.name ?? caseKey}</dd>
                <dt>Giai đoạn</dt><dd>{tStatus(phase)}</dd>
                <dt>Kích hoạt / Khôi phục</dt>
                <dd>{fmtDurationVi(Number(plan.start_s ?? plan.activate_s))} / {fmtDurationVi(Number(plan.end_s ?? plan.restore_s))}</dd>
                <dt>Làn ảnh hưởng</dt>
                <dd className="rf-u-mono">{affectedLanes.slice(0, 6).join(', ') || 'Chưa có dữ liệu'}</dd>
              </dl>
            ) : (
              <EmptyState title="Không có sự kiện gốc" description="Kịch bản hiện tại mô phỏng lưu thông bình thường." />
            )}
          </div>

          <div className="rf-card">
            <h3>Sự kiện vận hành trong phiên ({managed.length})</h3>
            {managed.length === 0 ? (
              <EmptyState title="Chưa có sự kiện vận hành" description="Tạo sự kiện ở khung bên trái để thử nghiệm tác động thời gian thực." />
            ) : (
              <div className="rf-table-wrap">
                <table className="rf-table">
                  <thead><tr><th>Tên</th><th>Trạng thái</th><th>Đối tượng</th><th>Thao tác</th></tr></thead>
                  <tbody>
                    {managed.map((e) => (
                      <tr key={e.event_id}>
                        <td>{e.name}</td>
                        <td><StatusPill tone={evTone(e.status)} label={EV_STATUS_VI[e.status] ?? e.status} /></td>
                        <td className="rf-u-mono">{e.targets.join(', ') || 'Toàn mạng'}</td>
                        <td>
                          {['ACTIVE', 'SCHEDULED'].includes(e.status) && (
                            <button className="rf-btn" disabled={!canOperate} onClick={() => void handleRestore(e.event_id)}>
                              {e.status === 'SCHEDULED' ? 'Hủy' : 'Khôi phục'}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Minimal 2D Map Studio & Simulated Overlay Configuration */}
      <div className="rf-grid-2" style={{ marginBottom: 14 }}>
        <div className="rf-card" data-panel="map-studio-2d">
          <h3>Không gian biên tập bản đồ 2D tối giản</h3>
          <img
            src={`/api/v1/catalog/preview/${scenario?.map_key || 'm01'}.svg`}
            alt={`Sơ đồ mạng đường 2D ${(scenario?.map_key || 'm01').toUpperCase()}`}
            style={{ width: '100%', height: 155, objectFit: 'contain', background: '#e6ecf2', borderRadius: 4, display: 'block' }}
          />
          <div className="rf-meta" style={{ marginTop: 6 }}>
            Chỉ đọc hình học đường gốc liên tục từ dữ liệu bản đồ hiện hành. Không chỉnh sửa mạng SUMO.
          </div>
        </div>

        <div className="rf-card" data-panel="overlay-config">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <h3 style={{ margin: 0 }}>Lớp phủ hạ tầng mô phỏng ({overlays.length})</h3>
            <select className="rf-select" value={ovlType} onChange={(e) => setOvlType(e.target.value)}>
              <option value="FIXED_CAMERA">Camera cố định</option>
              <option value="TRAFFIC_SENSOR">Cảm biến giao thông</option>
              <option value="VARIABLE_MESSAGE_SIGN">Biển báo VMS</option>
              <option value="DIRECTIONAL_BOARD">Bảng chỉ hướng động</option>
            </select>
          </div>
          {overlays.length === 0 ? (
            <EmptyState title="Chưa có lớp phủ mô phỏng" description="Tìm đối tượng ở khung bên trên và bấm Đặt lớp phủ để lưu cấu hình tách biệt." />
          ) : (
            <div className="rf-table-wrap">
              <table className="rf-table">
                <thead><tr><th>Loại</th><th>Đối tượng</th><th>Trạng thái</th><th>Thao tác</th></tr></thead>
                <tbody>
                  {overlays.map((o) => (
                    <tr key={o.overlay_id}>
                      <td>{tDeviceType(o.device_type)}</td>
                      <td className="rf-u-mono">{o.target_id}</td>
                      <td>Chỉ cấu hình</td>
                      <td>
                        <button
                          className="rf-btn danger"
                          disabled={!canOperate}
                          onClick={() => void client.requestJson(`/api/v1/map/overlays/${encodeURIComponent(o.overlay_id)}`, { method: 'DELETE' }).then(() => refreshEvents())}
                        >
                          Xóa
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      <div className="rf-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <h3 style={{ margin: 0 }}>Nhật ký điều hành và kiểm toán phiên hiện tại ({audit.length + runEvents.length})</h3>
          {previousRunEvents.length > 0 && (
            <button className="rf-btn" onClick={() => setShowHistory((h) => !h)}>
              {showHistory ? 'Ẩn lịch sử phiên trước' : `Xem lịch sử phiên trước (${previousRunEvents.length})`}
            </button>
          )}
        </div>
        {audit.length === 0 && runEvents.length === 0 ? (
          <EmptyState title="Chưa có hoạt động nào trong phiên hiện tại" />
        ) : (
          <div className="rf-table-wrap">
            <table className="rf-table">
              <thead><tr><th>Thời điểm</th><th>Nguồn</th><th>Hành động</th><th>Chi tiết</th></tr></thead>
              <tbody>
                {audit.slice(-10).reverse().map((a, i) => (
                  <tr key={`a-${i}`}>
                    <td className="rf-u-mono">{Number(a.sim_s ?? 0).toFixed(1)} s</td>
                    <td>Sự kiện</td>
                    <td>{EV_STATUS_VI[String(a.action)] ?? String(a.action)}</td>
                    <td>{String(a.name ?? '')} {a.detail ? `(${String(a.detail)})` : ''}</td>
                  </tr>
                ))}
                {runEvents.map((e, i) => (
                  <tr key={`r-${i}`}>
                    <td className="rf-u-mono">{new Date(e.at_ms).toLocaleTimeString('vi-VN')}</td>
                    <td>Phiên</td>
                    <td>{tEventKind(e.event_kind)}</td>
                    <td>{fmtActionSummaryVi(e.event_kind, e.payload)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {showHistory && previousRunEvents.length > 0 && (
        <div className="rf-card" style={{ marginTop: 12 }}>
          <h3>Lịch sử phiên trước ({previousRunEvents.length})</h3>
          <div className="rf-table-wrap">
            <table className="rf-table">
              <thead><tr><th>Thời điểm</th><th>Loại sự kiện</th><th>Nội dung</th></tr></thead>
              <tbody>
                {previousRunEvents.map((e, i) => (
                  <tr key={`h-${i}`}>
                    <td className="rf-u-mono">{new Date(e.at_ms).toLocaleTimeString('vi-VN')}</td>
                    <td>{tEventKind(e.event_kind)}</td>
                    <td>{fmtActionSummaryVi(e.event_kind, e.payload)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
