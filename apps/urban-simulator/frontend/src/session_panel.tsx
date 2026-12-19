import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { SessionClient } from '../../../../shared/ui/sessionClient';

function Panel() {
  const client = useMemo(
    () =>
      new SessionClient({
        app: 'urban',
        channels: ['session', 'traffic', 'signals', 'uavs', 'events'],
        maxHz: 5,
      }),
    [],
  );
  const snap = useSyncExternalStore(client.subscribe, client.getSnapshot);

  useEffect(() => {
    void client.start();
    return () => client.dispose();
  }, [client]);

  async function act(action: string) {
    try {
      await client.requestJson(`/api/v1/session/${action}`, { method: 'POST' });
    } catch (e) {
      alert(String(e));
    }
  }

  return (
    <main style={{ maxWidth: 1000, margin: '40px auto', fontFamily: 'system-ui', padding: 20 }}>
      <h1>ReFlux · Urban Simulator</h1>
      <p>OC-06B automatic cookie session &amp; WS v2 transport (no manual token required).</p>
      <p>
        <strong>Connection:</strong> {snap.connectionState} | <strong>Role:</strong>{' '}
        {snap.auth?.role ?? '—'} | <strong>Seq:</strong> {snap.stateSeq} | <strong>Gaps:</strong>{' '}
        {snap.gaps} | <strong>Resyncs:</strong> {snap.resyncs}{' '}
        <button onClick={() => client.retry()}>Reconnect</button>
      </p>
      {snap.error && <p role="alert">{snap.error}</p>}
      {snap.session && (
        <>
          <h2>
            {snap.session.map_id} · {snap.session.status}
          </h2>
          <p>
            Session: {snap.session.session_id} · Run: {snap.session.run_id ?? '—'} · Rev:{' '}
            {snap.session.map_revision}
          </p>
          <p>
            Tick: {snap.session.tick} · {(snap.session.simulation_ms / 1000).toFixed(1)} s ·
            Vehicles: {snap.vehicles.size} · Signals: {snap.signals.size} · UAVs: {snap.uavs.size}
          </p>
          <div>
            {['start', 'pause', 'resume', 'step', 'reset', 'stop'].map((a) => (
              <button key={a} onClick={() => void act(a)} style={{ marginRight: 8 }}>
                {a}
              </button>
            ))}
          </div>
          <p>Observation: {String(snap.observation?.status ?? 'UNAVAILABLE')}</p>
          <pre>{JSON.stringify(snap.reliableEvents.slice(-5), null, 2)}</pre>
        </>
      )}
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<Panel />);
