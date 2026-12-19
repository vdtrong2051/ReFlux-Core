import { useState } from 'react';
import type { ClientSnapshotState } from '../../../../../shared/ui/sessionClient';
import { EmptyState, StatusPill } from '../../../../../shared/ui/components';
import {
  EVENT_CASE_LABELS,
  OPTIMIZER_MODE_LABELS,
  fmtActionSummaryVi,
  fmtDurationVi,
  tDeviceType,
  tEventKind,
  tProvenance,
  tStatus,
  tUavRole,
} from '../../../../../shared/ui/i18n';
import type { AuditItem, CatalogMapItem, OverlayDevice, ScenarioInfo, ScreenId } from '../types';

export function MapSelectionScreen({
  maps,
  activeMapKey,
  activeProfile,
  canSwitch,
  switching,
  onPickForSetup,
  onSwitchNow,
}: {
  maps: CatalogMapItem[];
  activeMapKey: string | null;
  activeProfile: string | null;
  canSwitch: boolean;
  switching: boolean;
  onPickForSetup: (mapKey: string, profile?: string) => void;
  onSwitchNow: (mapKey: string, profile: string | null) => void;
}) {
  return (
    <div className="rf-page" data-screen="maps">
      <div className="rf-page-head">
        <div>
          <h2>Chọn khu vực mô phỏng</h2>
          <p>Bốn khu vực đô thị Đà Nẵng đã được kiểm chứng. Hình xem trước được sinh trực tiếp từ dữ liệu đường gốc.</p>
        </div>
        <span className="rf-tag blue">{maps.length} khu vực khả dụng</span>
      </div>

      {!maps.length && (
        <EmptyState title="Đang tải danh mục bản đồ" description="Vui lòng chờ máy chủ phản hồi thông tin các khu vực mô phỏng." />
      )}

      <div className="rf-grid-2">
        {maps.map((m) => {
          const isActive = m.map_key === activeMapKey;
          const defaultProf = m.profiles.find((p) => p.id === 'normal')?.id ?? m.profiles[0]?.id ?? null;
          const eventNames = m.events.map((e) => EVENT_CASE_LABELS['vi-VN'][e.case]?.name ?? e.case);
          return (
            <div key={m.map_key} className={`rf-card${isActive ? ' active-map' : ''}`} data-map-card={m.map_key}>
              {m.preview_url && (
                <img
                  className="rf-map-preview"
                  src={m.preview_url}
                  alt={`Xem trước mạng lưới đường ${m.title}`}
                />
              )}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8, marginBottom: 6 }}>
                <div>
                  <h3>{m.map_key.toUpperCase()} — {m.title}</h3>
                  <div className="rf-meta">{m.description}</div>
                </div>
                {isActive ? (
                  <StatusPill tone="ok" label="Đang mở" />
                ) : (
                  <StatusPill tone={m.scene_available ? 'info' : 'danger'} label={m.scene_available ? 'Sẵn sàng' : 'Thiếu dữ liệu'} />
                )}
              </div>

              <dl className="rf-kv" style={{ margin: '10px 0' }}>
                <dt>Bộ điều khiển đèn</dt>
                <dd>{m.signal_controllers_count.toLocaleString('vi-VN')} bộ</dd>
                <dt>Đầu đèn tín hiệu</dt>
                <dd>{m.signal_heads_count.toLocaleString('vi-VN')} đầu đèn</dd>
                <dt>Thiết bị cấu hình</dt>
                <dd>{m.device_count.toLocaleString('vi-VN')} thiết bị</dd>
                <dt>Đồ thị điều phối</dt>
                <dd>{m.has_coordination ? 'Có hỗ trợ' : 'Chưa hỗ trợ'}</dd>
                <dt>Kịch bản sự kiện</dt>
                <dd>{eventNames.length > 0 ? eventNames.join('; ') : 'Lưu thông đô thị bình thường'}</dd>
              </dl>

              <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
                <button
                  className="rf-btn primary"
                  disabled={!canSwitch || switching || !m.scene_available}
                  onClick={() => onSwitchNow(m.map_key, defaultProf)}
                >
                  {switching && !isActive ? 'Đang chuyển…' : isActive ? 'Mở lại mặc định' : 'Mở khu vực'}
                </button>
                <button className="rf-btn" onClick={() => onPickForSetup(m.map_key, defaultProf ?? undefined)}>
                  Cấu hình kịch bản
                </button>
              </div>

              <details className="rf-details">
                <summary>Chi tiết kỹ thuật</summary>
                <div className="rf-details-body rf-u-mono">
                  Native: {m.native_revision}<br />
                  Scene: {m.scene_revision}<br />
                  Hồ sơ: {m.profiles.map((p) => p.id).join(', ') || 'probes-only'}
                  {isActive && activeProfile ? ` (đang chọn: ${activeProfile})` : ''}
                </div>
              </details>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function ScenarioSetupScreen({
  maps,
  selectedMapKey,
  selectedProfile,
  optimizerMode,
  canSwitch,
  switching,
  onChangeMap,
  onChangeProfile,
  onChangeOptimizerMode,
  onApply,
}: {
  maps: CatalogMapItem[];
  selectedMapKey: string;
  selectedProfile: string;
  optimizerMode: string;
  canSwitch: boolean;
  switching: boolean;
  onChangeMap: (k: string) => void;
  onChangeProfile: (p: string) => void;
  onChangeOptimizerMode: (m: string) => void;
  onApply: () => void;
}) {
  const item = maps.find((m) => m.map_key === selectedMapKey) ?? maps[0];
  const profMeta = item?.profiles.find((p) => p.id === selectedProfile);
  const optInfo = OPTIMIZER_MODE_LABELS['vi-VN'][optimizerMode];
  const demandProfiles = (item?.profiles ?? []).filter((p) => p.kind === 'demand');
  const eventProfiles = (item?.profiles ?? []).filter((p) => p.kind === 'event_arm');

  return (
    <div className="rf-page" data-screen="setup">
      <div className="rf-page-head">
        <div>
          <h2>Thiết lập kịch bản mô phỏng</h2>
          <p>Chọn khu vực, kịch bản và chế độ điều phối đã được hỗ trợ. Các tham số seed và dữ liệu gốc được khóa bảo toàn.</p>
        </div>
      </div>

      <div className="rf-grid-2">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="rf-card">
            <h3>Khu vực mô phỏng</h3>
            <div className="rf-field">
              <label htmlFor="setup-map">Khu vực</label>
              <select id="setup-map" value={selectedMapKey} onChange={(e) => onChangeMap(e.target.value)}>
                {maps.map((m) => (
                  <option key={m.map_key} value={m.map_key}>
                    {m.map_key.toUpperCase()} — {m.title}
                  </option>
                ))}
              </select>
            </div>
            {item && <div className="rf-meta">{item.description}</div>}
          </div>

          <div className="rf-card">
            <h3>Kịch bản giao thông và mật độ phương tiện</h3>
            <div className="rf-field">
              <label htmlFor="setup-profile">Hồ sơ chạy</label>
              <select id="setup-profile" value={selectedProfile} onChange={(e) => onChangeProfile(e.target.value)}>
                <option value="">Kiểm tra hạ tầng cơ bản (chỉ xe thăm dò)</option>
                {demandProfiles.length > 0 && (
                  <optgroup label="Mật độ lưu thông bình thường">
                    {demandProfiles.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label} {p.vehicles ? `(${p.vehicles} xe)` : ''}
                      </option>
                    ))}
                  </optgroup>
                )}
                {eventProfiles.length > 0 && (
                  <optgroup label="Kịch bản sự kiện chính thức">
                    {eventProfiles.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label}
                      </option>
                    ))}
                  </optgroup>
                )}
              </select>
            </div>
            <div className="rf-meta">
              {profMeta?.kind === 'event_arm'
                ? 'Nhánh kịch bản chính thức dùng để đối chứng giữa điều kiện cơ sở và khi có sự kiện.'
                : 'Hồ sơ lưu lượng đã ghim seed ngẫu nhiên nhằm đảm bảo khả năng tái lập.'}
            </div>
          </div>

          <div className="rf-card">
            <h3>Chế độ điều phối</h3>
            <div className="rf-field">
              <label htmlFor="setup-opt">Bộ tối ưu giao thông</label>
              <select id="setup-opt" value={optimizerMode} onChange={(e) => onChangeOptimizerMode(e.target.value)}>
                {Object.entries(OPTIMIZER_MODE_LABELS['vi-VN']).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v.label}
                  </option>
                ))}
              </select>
            </div>
            {optInfo && <div className="rf-meta">{optInfo.desc}</div>}
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="rf-card">
            <h3>Thông số mô phỏng</h3>
            <dl className="rf-kv">
              <dt>Seed ngẫu nhiên</dt>
              <dd>{profMeta?.seed ?? 101} (đã khóa)</dd>
              <dt>Bước vật lý SUMO</dt>
              <dd>Cố định theo kịch bản</dd>
              <dt>Hỗ trợ điều phối</dt>
              <dd>{item?.has_coordination ? 'Có đồ thị điều phối' : 'Chưa hỗ trợ'}</dd>
            </dl>
          </div>

          <div className="rf-card">
            <h3>Kiểm tra trước khi chạy</h3>
            {item ? (
              <dl className="rf-kv">
                <dt>Dữ liệu bản đồ 3D</dt>
                <dd>{item.scene_available ? 'Đầy đủ' : 'Thiếu dữ liệu'}</dd>
                <dt>Gói kịch bản</dt>
                <dd>{item.runtime_available ? 'Sẵn sàng' : 'Chỉ thăm dò'}</dd>
                <dt>Bộ điều khiển đèn</dt>
                <dd>{item.signal_controllers_count.toLocaleString('vi-VN')} bộ</dd>
                <dt>Đầu đèn tín hiệu</dt>
                <dd>{item.signal_heads_count.toLocaleString('vi-VN')} đầu đèn</dd>
                <dt>Thiết bị cấu hình</dt>
                <dd>{item.device_count.toLocaleString('vi-VN')} thiết bị</dd>
                <dt>Sự kiện kịch bản</dt>
                <dd>
                  {item.events.length > 0
                    ? item.events.map((e) => EVENT_CASE_LABELS['vi-VN'][e.case]?.name ?? e.case).join('; ')
                    : 'Không có'}
                </dd>
              </dl>
            ) : (
              <div className="rf-meta">Chưa có dữ liệu kiểm tra.</div>
            )}

            <div style={{ marginTop: 14 }}>
              <button className="rf-btn primary" disabled={!canSwitch || switching || !item?.scene_available} onClick={onApply}>
                {switching ? 'Đang khởi tạo mô phỏng…' : 'Áp dụng và khởi tạo mô phỏng'}
              </button>
              {!canSwitch && (
                <div className="rf-meta" style={{ marginTop: 8 }}>
                  Phiên hiện tại ở chế độ chỉ đọc; cần tài khoản vận hành để khởi tạo hoặc chuyển khu vực.
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

export function EventManagerScreen({
  scenario,
  snap,
}: {
  scenario: ScenarioInfo | null;
  snap: ClientSnapshotState;
}) {
  const [showHistory, setShowHistory] = useState(false);
  const plan = scenario?.event_plan;
  const notice = scenario?.road_notice ?? (snap.observation?.road_notice as Record<string, unknown> | undefined);
  const caseKey = String(plan?.case ?? notice?.case ?? '');
  const caseInfo = EVENT_CASE_LABELS['vi-VN'][caseKey];
  const phase = String(notice?.phase ?? (scenario?.event_arm === 'event' ? 'WAITING' : 'NONE'));
  const affectedLanes = Array.isArray(plan?.affected_lanes) ? (plan?.affected_lanes as string[]) : [];
  const startS = Number(plan?.start_s ?? plan?.activate_s);
  const endS = Number(plan?.end_s ?? plan?.restore_s);

  // Separate current run events from previous run history strictly by run_id
  const currentRunId = snap.runId;
  const currentRunEvents = snap.reliableEvents
    .filter((e) => {
      const evRun = (e.payload as Record<string, unknown>)?.session
        ? ((e.payload as Record<string, unknown>).session as Record<string, unknown>)?.run_id
        : null;
      return !currentRunId || !evRun || evRun === currentRunId;
    })
    .slice()
    .reverse();

  const previousRunEvents = snap.reliableEvents
    .filter((e) => {
      const evRun = (e.payload as Record<string, unknown>)?.session
        ? ((e.payload as Record<string, unknown>).session as Record<string, unknown>)?.run_id
        : null;
      return Boolean(currentRunId && evRun && evRun !== currentRunId);
    })
    .slice()
    .reverse();

  return (
    <div className="rf-page" data-screen="events">
      <div className="rf-page-head">
        <div>
          <h2>Quản lý sự kiện giao thông</h2>
          <p>Theo dõi sự kiện theo kịch bản và nhật ký điều hành của phiên hiện tại.</p>
        </div>
        <StatusPill
          tone={phase === 'ACTIVE' ? 'warn' : phase === 'RESTORED' ? 'ok' : 'neutral'}
          label={`Trạng thái: ${tStatus(phase)}`}
        />
      </div>

      <div className="rf-grid-2" style={{ marginBottom: 14 }}>
        <div className="rf-card">
          <h3>Sự kiện kịch bản hiện tại</h3>
          {plan ? (
            <dl className="rf-kv">
              <dt>Tên sự kiện</dt>
              <dd>{caseInfo?.name ?? caseKey}</dd>
              <dt>Khu vực</dt>
              <dd>{scenario?.map_key?.toUpperCase()}</dd>
              <dt>Tác động dự kiến</dt>
              <dd>{caseInfo?.impact ?? 'Theo cấu hình kịch bản'}</dd>
              <dt>Thời điểm kích hoạt</dt>
              <dd>{Number.isFinite(startS) ? fmtDurationVi(startS) : 'Chưa có dữ liệu'}</dd>
              <dt>Thời điểm khôi phục</dt>
              <dd>{Number.isFinite(endS) ? fmtDurationVi(endS) : 'Chưa có dữ liệu'}</dd>
              <dt>Giai đoạn</dt>
              <dd>{tStatus(phase)}</dd>
            </dl>
          ) : (
            <EmptyState title="Không có sự kiện hạn chế giao thông" description="Hồ sơ hiện tại mô phỏng lưu thông đô thị bình thường." />
          )}
        </div>

        <div className="rf-card">
          <h3>Phạm vi làn và đoạn đường ảnh hưởng</h3>
          {affectedLanes.length > 0 ? (
            <>
              <div className="rf-meta" style={{ marginBottom: 8 }}>
                {affectedLanes.length} làn/đoạn đường được cấu hình hạn chế trong kịch bản:
              </div>
              <div>
                {affectedLanes.slice(0, 12).map((lid) => (
                  <span key={lid} className="rf-tag amber rf-u-mono">{lid}</span>
                ))}
                {affectedLanes.length > 12 && (
                  <span className="rf-tag">và {affectedLanes.length - 12} làn khác</span>
                )}
              </div>
              <details className="rf-details">
                <summary>Chi tiết kỹ thuật sự kiện</summary>
                <div className="rf-details-body rf-u-mono">
                  {JSON.stringify({ event_arm: scenario?.event_arm, actions: plan?.actions ?? [], affected_lanes: affectedLanes }, null, 2)}
                </div>
              </details>
            </>
          ) : (
            <EmptyState title="Không có làn bị hạn chế" description="Chưa ghi nhận hạn chế tốc độ hoặc đóng làn trên kịch bản này." />
          )}
        </div>
      </div>

      <div className="rf-card" style={{ marginBottom: 14 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <h3 style={{ margin: 0 }}>Nhật ký điều hành phiên hiện tại ({currentRunEvents.length})</h3>
          {previousRunEvents.length > 0 && (
            <button className="rf-btn" onClick={() => setShowHistory((x) => !x)}>
              {showHistory ? 'Ẩn lịch sử phiên trước' : `Xem lịch sử phiên trước (${previousRunEvents.length})`}
            </button>
          )}
        </div>
        {currentRunEvents.length === 0 ? (
          <EmptyState title="Chưa có sự kiện điều hành" description="Các thao tác bắt đầu, tạm dừng, đổi tốc độ và lệnh điều phối sẽ hiển thị tại đây." />
        ) : (
          <div className="rf-table-wrap">
            <table className="rf-table">
              <thead>
                <tr>
                  <th>Thời điểm</th>
                  <th>Loại sự kiện</th>
                  <th>Nội dung</th>
                </tr>
              </thead>
              <tbody>
                {currentRunEvents.slice(0, 25).map((e, i) => (
                  <tr key={i}>
                    <td className="rf-u-mono">{new Date(e.at_ms).toLocaleTimeString('vi-VN')}</td>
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
        <div className="rf-card">
          <h3>Lịch sử phiên trước ({previousRunEvents.length})</h3>
          <div className="rf-table-wrap">
            <table className="rf-table">
              <thead>
                <tr>
                  <th>Thời điểm</th>
                  <th>Loại sự kiện</th>
                  <th>Nội dung</th>
                </tr>
              </thead>
              <tbody>
                {previousRunEvents.slice(0, 20).map((e, i) => (
                  <tr key={i}>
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

export function InfrastructureInspectorScreen({
  devices,
  configuredCount,
  snap,
  onFocusDevice,
  onSwitchScreen,
}: {
  devices: OverlayDevice[];
  configuredCount: number;
  snap: ClientSnapshotState;
  onFocusDevice: (d: OverlayDevice) => void;
  onSwitchScreen: (s: ScreenId) => void;
}) {
  const [filterType, setFilterType] = useState<string>('ALL');
  const [filterStation, setFilterStation] = useState<string>('ALL');
  const [query, setQuery] = useState('');

  const types = Array.from(new Set(devices.map((d) => d.device_type))).sort();
  const stations = Array.from(new Set(devices.map((d) => d.station_id).filter(Boolean) as string[])).sort();
  const filtered = devices.filter((d) => {
    if (filterType !== 'ALL' && d.device_type !== filterType) return false;
    if (filterStation !== 'ALL' && d.station_id !== filterStation) return false;
    if (query.trim()) {
      const q = query.trim().toLowerCase();
      return d.device_id.toLowerCase().includes(q) || String(d.station_id ?? '').toLowerCase().includes(q);
    }
    return true;
  });

  const uavs = Array.from(snap.uavs.values());
  const readyCount = uavs.filter((u) => u.state === 'READY' || u.state === 'IDLE').length;
  const missionCount = uavs.filter((u) => ['TAKEOFF', 'TRANSIT', 'ON_MISSION'].includes(u.state)).length;
  const returningCount = uavs.filter((u) => ['RETURNING', 'LANDING'].includes(u.state)).length;
  const chargingCount = uavs.filter((u) => u.state === 'CHARGING').length;

  return (
    <div className="rf-page" data-screen="infra">
      <div className="rf-page-head">
        <div>
          <h2>Hạ tầng và đội UAV</h2>
          <p>Phân biệt rõ thiết bị đã đăng ký và thiết bị đang hoạt động thực tế. Chọn một dòng để phóng tới trên bản đồ 3D.</p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <input
            className="rf-select"
            placeholder="Tìm mã thiết bị hoặc trạm…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <select className="rf-select" value={filterStation} onChange={(e) => setFilterStation(e.target.value)}>
            <option value="ALL">Tất cả trạm</option>
            {stations.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <select className="rf-select" value={filterType} onChange={(e) => setFilterType(e.target.value)}>
            <option value="ALL">Tất cả loại thiết bị</option>
            {types.map((t) => (
              <option key={t} value={t}>{tDeviceType(t)}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="rf-grid-4" style={{ marginBottom: 14 }}>
        <div className="rf-card">
          <div className="rf-kpi-num">{devices.length > 0 ? devices.length : configuredCount}</div>
          <div className="rf-kpi-lbl">{devices.length > 0 ? 'Thiết bị đã nạp vào phiên' : 'Thiết bị đã cấu hình'}</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{uavs.length}</div>
          <div className="rf-kpi-lbl">UAV đã đăng ký ({readyCount} sẵn sàng)</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{missionCount}</div>
          <div className="rf-kpi-lbl">UAV đang bay / làm nhiệm vụ</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{returningCount + chargingCount}</div>
          <div className="rf-kpi-lbl">Đang quay về ({returningCount}) / sạc ({chargingCount})</div>
        </div>
      </div>

      {uavs.length > 0 && (
        <div className="rf-card" style={{ marginBottom: 14 }}>
          <h3>Danh sách UAV theo trạng thái thực tế ({uavs.length})</h3>
          <div className="rf-table-wrap">
            <table className="rf-table">
              <thead>
                <tr>
                  <th>Mã UAV</th>
                  <th>Vai trò</th>
                  <th>Trạng thái</th>
                  <th>Mức pin</th>
                  <th>Trạm phụ trách</th>
                  <th>Nhiệm vụ</th>
                </tr>
              </thead>
              <tbody>
                {uavs.map((u) => (
                  <tr
                    key={u.uav_id}
                    className="clickable"
                    onClick={() => {
                      if (u.position) {
                        onFocusDevice({
                          device_id: u.uav_id,
                          device_type: String(u.role),
                          geo: u.position,
                          operational_state: u.state,
                          health_state: String(u.health_state ?? 'HEALTHY'),
                          connectivity_state: String(u.connectivity_state ?? 'ONLINE'),
                          station_id: u.station_id ? String(u.station_id) : null,
                          battery_pct: Number(u.battery_pct ?? 0),
                          mission_id: u.mission_id ? String(u.mission_id) : null,
                          source_provenance: 'SIMULATED',
                        });
                        onSwitchScreen('workspace');
                      }
                    }}
                  >
                    <td className="rf-u-mono">{u.uav_id}</td>
                    <td>{tUavRole(u.role)}</td>
                    <td>{tStatus(u.state)}</td>
                    <td>{Number(u.battery_pct ?? 0).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}%</td>
                    <td>{String(u.station_id ?? '—')}</td>
                    <td>{u.mission_id ? String(u.mission_id) : 'Chưa giao nhiệm vụ'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="rf-table-wrap">
        <table className="rf-table">
          <thead>
            <tr>
              <th>Mã thiết bị</th>
              <th>Nhóm thiết bị</th>
              <th>Trạng thái</th>
              <th>Kết nối</th>
              <th>Trạm / Cụm</th>
              <th>Nguồn gốc</th>
            </tr>
          </thead>
          <tbody>
            {filtered.slice(0, 180).map((d) => (
              <tr
                key={d.device_id}
                className="clickable"
                onClick={() => {
                  onFocusDevice(d);
                  onSwitchScreen('workspace');
                }}
              >
                <td className="rf-u-mono">{d.device_id}</td>
                <td>{tDeviceType(d.device_type)}</td>
                <td>{tStatus(d.operational_state)}</td>
                <td>{tStatus(d.connectivity_state)}</td>
                <td>{d.station_id ?? d.cluster_id ?? '—'}</td>
                <td>{tProvenance(d.source_provenance ?? 'SIMULATED')}</td>
              </tr>
            ))}
            {filtered.length === 0 && (
              <tr>
                <td colSpan={6} className="rf-meta" style={{ textAlign: 'center', padding: 18 }}>
                  {devices.length === 0
                    ? 'Hãy bấm Bắt đầu để nạp trạng thái trực tiếp của các thiết bị vào phiên.'
                    : 'Không tìm thấy thiết bị khớp với bộ lọc hiện tại.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function ReplayResultsScreen({
  snap,
  auditItems,
  vehHistory,
}: {
  snap: ClientSnapshotState;
  auditItems: AuditItem[];
  vehHistory: Array<{ t: number; count: number }>;
}) {
  const opt = (snap.observation?.optimizer ?? snap.optimizer) as Record<string, unknown> | undefined;
  const counters = (opt?.counters as Record<string, number>) ?? {};
  const detections = (opt?.detections as Array<Record<string, unknown>>) ?? [];
  const trafficState = (opt?.traffic_state as Record<string, unknown>) ?? null;
  const optMode = opt?.mode ? String(opt.mode) : null;
  const waitingVal = typeof trafficState?.total_waiting_s === 'number' ? trafficState.total_waiting_s : null;
  const queueVal = typeof trafficState?.halting_count === 'number' ? trafficState.halting_count : null;

  // Build simple SVG line path for real sampled vehicle counts
  const chartW = 540;
  const chartH = 110;
  const maxVeh = Math.max(5, ...vehHistory.map((p) => p.count));
  const lineD =
    vehHistory.length >= 2
      ? vehHistory
          .map((pt, i) => {
            const x = (i / (vehHistory.length - 1)) * (chartW - 20) + 10;
            const y = chartH - 14 - (pt.count / maxVeh) * (chartH - 26);
            return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
          })
          .join(' ')
      : '';

  return (
    <div className="rf-page" data-screen="results">
      <div className="rf-page-head">
        <div>
          <h2>Kết quả và lịch sử vận hành</h2>
          <p>Số liệu trực tiếp từ phiên mô phỏng hiện tại. Chế độ phát lại dài hạn và xuất báo cáo chi tiết đang được hoàn thiện.</p>
        </div>
        <StatusPill tone="info" label="Dữ liệu trực tiếp" />
      </div>

      <div className="rf-grid-4" style={{ marginBottom: 14 }}>
        <div className="rf-card">
          <div className="rf-kpi-num">{snap.session ? fmtDurationVi(snap.session.simulation_ms / 1000) : 'Chưa có dữ liệu'}</div>
          <div className="rf-kpi-lbl">Thời gian mô phỏng</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{snap.session ? snap.vehicles.size.toLocaleString('vi-VN') : 'Chưa có dữ liệu'}</div>
          <div className="rf-kpi-lbl">Phương tiện đang lưu thông</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{waitingVal !== null ? fmtDurationVi(waitingVal) : 'Chưa có dữ liệu'}</div>
          <div className="rf-kpi-lbl">Tổng thời gian chờ</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{queueVal !== null ? `${queueVal} xe` : 'Chưa có dữ liệu'}</div>
          <div className="rf-kpi-lbl">Số xe đang dừng chờ</div>
        </div>
      </div>

      <div className="rf-grid-4" style={{ marginBottom: 14 }}>
        <div className="rf-card">
          <div className="rf-kpi-num">{optMode ? (OPTIMIZER_MODE_LABELS['vi-VN'][optMode]?.label ?? optMode) : 'Chưa có dữ liệu'}</div>
          <div className="rf-kpi-lbl">Chế độ điều phối</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{counters.proposals ?? 0}</div>
          <div className="rf-kpi-lbl">Đề xuất tối ưu đã tạo</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{counters.executed ?? 0}</div>
          <div className="rf-kpi-lbl">Lệnh điều phối đã thực thi</div>
        </div>
        <div className="rf-card">
          <div className="rf-kpi-num">{opt?.fallback_active ? 'Đang bật' : 'Bình thường'}</div>
          <div className="rf-kpi-lbl">Chế độ dự phòng</div>
        </div>
      </div>

      <div className="rf-card" style={{ marginBottom: 14 }}>
        <h3>Biến thiên số lượng phương tiện theo thời gian</h3>
        {vehHistory.length >= 2 ? (
          <svg viewBox={`0 0 ${chartW} ${chartH}`} style={{ width: '100%', height: 118, display: 'block' }} role="img" aria-label="Biểu đồ số xe theo thời gian">
            <line x1="10" y1={chartH - 14} x2={chartW - 10} y2={chartH - 14} stroke="#cbd5e1" strokeWidth="1" />
            <path d={lineD} fill="none" stroke="#2563eb" strokeWidth="2" strokeLinejoin="round" />
            <text x="10" y="13" fill="#475569" fontSize="10">Cao nhất: {maxVeh} xe ({vehHistory.length} mẫu thực tế)</text>
          </svg>
        ) : (
          <EmptyState title="Chưa đủ dữ liệu mẫu" description="Hãy chạy mô phỏng ít nhất vài giây để hiển thị diễn biến lưu lượng thực tế." />
        )}
      </div>

      <div className="rf-grid-2">
        <div className="rf-card">
          <h3>Phát hiện ùn tắc và sự cố ({detections.length})</h3>
          {detections.length === 0 ? (
            <EmptyState title="Chưa ghi nhận ùn tắc" description="Chưa có đoạn đường nào vượt ngưỡng phát hiện trong phiên này." />
          ) : (
            <div className="rf-table-wrap">
              <table className="rf-table">
                <thead>
                  <tr>
                    <th>Đoạn đường</th>
                    <th>Trạng thái</th>
                    <th>Nguồn</th>
                  </tr>
                </thead>
                <tbody>
                  {detections.slice(0, 12).map((d, i) => {
                    const loc = (d.location as Record<string, unknown>) ?? {};
                    return (
                      <tr key={i}>
                        <td className="rf-u-mono">{String(loc.edge_id ?? '—')}</td>
                        <td>{tStatus(String(d.state ?? ''))}</td>
                        <td>{String(d.source ?? '—')}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="rf-card">
          <h3>Lịch sử lệnh điều phối và hạ tầng ({auditItems.length})</h3>
          {auditItems.length === 0 ? (
            <EmptyState title="Chưa có lệnh điều phối" description="Các quyết định tối ưu và lệnh đèn/VMS sẽ được lưu vết tại đây." />
          ) : (
            <div className="rf-table-wrap">
              <table className="rf-table">
                <thead>
                  <tr>
                    <th>Thời điểm</th>
                    <th>Hành động</th>
                    <th>Đích</th>
                    <th>Kết quả</th>
                  </tr>
                </thead>
                <tbody>
                  {auditItems.slice(0, 15).map((r, i) => (
                    <tr key={i}>
                      <td className="rf-u-mono">{Number(r.at_s ?? 0).toFixed(1)} s</td>
                      <td>{r.action}</td>
                      <td className="rf-u-mono">{r.target}</td>
                      <td>{tStatus(r.status)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
