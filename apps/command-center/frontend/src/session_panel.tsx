import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { SessionClient } from '../../../../shared/ui/sessionClient';

const STATUS_VI: Record<string, string> = {
  READY: 'Sẵn sàng',
  RUNNING: 'Đang mô phỏng',
  PAUSED: 'Đã tạm dừng',
  STOPPED: 'Đã kết thúc',
  FAILED: 'Lỗi phiên',
};

const ROLE_VI: Record<string, string> = {
  OBSERVER: 'Người quan sát',
  OPERATOR: 'Người vận hành',
  ADMIN: 'Quản trị viên',
};

const CONN_VI: Record<string, string> = {
  loading: 'Đang kết nối',
  connected: 'Đã kết nối',
  stale: 'Dữ liệu trễ',
  disconnected: 'Mất kết nối',
  unavailable: 'Không khả dụng',
  error: 'Lỗi kết nối',
};

function Panel() {
  const client = useMemo(
    () =>
      new SessionClient({
        app: 'command',
        channels: ['session', 'signals', 'uavs', 'sensors', 'optimizer', 'coordination', 'events'],
        maxHz: 5,
      }),
    [],
  );
  const snap = useSyncExternalStore(client.subscribe, client.getSnapshot);

  useEffect(() => {
    void client.start();
    return () => client.dispose();
  }, [client]);

  const role = snap.auth?.role ? (ROLE_VI[snap.auth.role] ?? snap.auth.role) : 'Đang xác thực';
  const status = snap.session?.status ? (STATUS_VI[snap.session.status] ?? snap.session.status) : 'Chờ dữ liệu';

  return (
    <div style={{ fontFamily: '"Segoe UI", "Noto Sans", system-ui, sans-serif', background: '#f1f5f9', minHeight: '100vh', color: '#172b4d' }}>
      <header style={{ background: '#172b4d', color: '#fff', padding: '12px 20px', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div>
          <strong style={{ fontSize: 16 }}>ReFlux · Trung tâm điều hành</strong>
          <div style={{ fontSize: 12, color: '#93c5fd' }}>Phiên giám sát kỹ thuật tự động xác thực (giao diện đầy đủ thuộc OC-06E)</div>
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', fontSize: 12 }}>
          <span style={{ background: '#1d4ed8', padding: '4px 10px', borderRadius: 4, fontWeight: 600 }}>{role}</span>
          <button
            onClick={() => client.retry()}
            style={{ background: 'rgba(255,255,255,0.12)', color: '#fff', border: '1px solid rgba(255,255,255,0.3)', borderRadius: 4, padding: '5px 12px', cursor: 'pointer' }}
          >
            Kết nối lại
          </button>
        </div>
      </header>

      <main style={{ maxWidth: 960, margin: '24px auto', padding: '0 20px' }}>
        <section style={{ background: '#fff', border: '1px solid #cbd5e1', borderRadius: 6, padding: 18, marginBottom: 16 }}>
          <h2 style={{ margin: '0 0 12px', fontSize: 16 }}>Trạng thái phiên kết nối</h2>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 12 }}>
            <div><div style={{ fontSize: 11, color: '#475569' }}>Kết nối</div><strong style={{ color: snap.connectionState === 'connected' ? '#15803d' : '#b45309' }}>{CONN_VI[snap.connectionState] ?? snap.connectionState}</strong></div>
            <div><div style={{ fontSize: 11, color: '#475569' }}>Mô phỏng</div><strong>{status}</strong></div>
            <div><div style={{ fontSize: 11, color: '#475569' }}>Khu vực</div><strong>{snap.session?.map_id?.toUpperCase() ?? '—'}</strong></div>
            <div><div style={{ fontSize: 11, color: '#475569' }}>Thời gian mô phỏng</div><strong>{snap.session ? `${(snap.session.simulation_ms / 1000).toFixed(1)} giây` : '—'}</strong></div>
          </div>
          {snap.error && <p role="alert" style={{ color: '#b91c1c', marginTop: 12, marginBottom: 0 }}>Lỗi: {snap.error}</p>}
        </section>

        <section style={{ background: '#fff', border: '1px solid #cbd5e1', borderRadius: 6, padding: 18 }}>
          <h2 style={{ margin: '0 0 12px', fontSize: 16 }}>Chỉ số trực tiếp</h2>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 12 }}>
            <div style={{ padding: 12, background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 5 }}>
              <div style={{ fontSize: 11, color: '#475569' }}>UAV đã đăng ký</div>
              <div style={{ fontSize: 22, fontWeight: 700 }}>{snap.uavs.size}</div>
            </div>
            <div style={{ padding: 12, background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 5 }}>
              <div style={{ fontSize: 11, color: '#475569' }}>Quan sát cảm biến</div>
              <div style={{ fontSize: 22, fontWeight: 700 }}>{snap.observation?.status === 'AVAILABLE' ? 'Khả dụng' : 'Chưa có dữ liệu'}</div>
            </div>
            <div style={{ padding: 12, background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 5 }}>
              <div style={{ fontSize: 11, color: '#475569' }}>Sự kiện phiên hiện tại</div>
              <div style={{ fontSize: 22, fontWeight: 700 }}>{snap.reliableEvents.length}</div>
            </div>
          </div>
          <details style={{ marginTop: 14 }}>
            <summary style={{ cursor: 'pointer', fontSize: 12, color: '#475569' }}>Chi tiết kỹ thuật</summary>
            <div style={{ fontSize: 12, marginTop: 8, color: '#475569' }}>
              Run ID: {snap.runId ?? '—'} · Revision: {snap.mapRevision ?? '—'} · Seq: {snap.stateSeq} · Gaps: {snap.gaps}
            </div>
          </details>
        </section>
      </main>
    </div>
  );
}

createRoot(document.getElementById('root')!).render(<Panel />);
