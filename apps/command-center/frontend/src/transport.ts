import { type Frame, type Metrics, type Status, type ObserverMap, type Packet } from './contracts.ts';
import { SessionClient } from '../../../../shared/ui/sessionClient.ts';

export const sessionClient = new SessionClient({
  app: 'command',
  channels: ['session', 'signals', 'uavs', 'sensors', 'optimizer', 'coordination', 'events'],
  maxHz: 5,
});

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return sessionClient.requestJson<T>('/api/v1/' + path, init);
}

const emptyStatus: Status = {
  state: 'Standby',
  fresh: false,
  session_id: null,
  map_id: null,
  run_id: null,
  tick: null,
  gaps: 0,
  rejected: 0,
  received_ms: null,
  heartbeat_age_ms: null,
  frame_age_ms: null,
  error: null,
};

export type View = {
  status: Status;
  map: ObserverMap | null;
  frame: Frame | null;
  metrics: Metrics | null;
  error: string | null;
  receivedAt: number | null;
  browserGaps: number;
  receiptMs: number | null;
};

export type BenchRow = {
  session: string;
  run: string;
  tick: number;
  count: number;
  map_id: string;
  map_revision: string;
  map_hash: string;
  geometry_hash: string;
  receipt_ms: number;
  draw_ms: number;
  signals: Record<string, string>;
  state: string;
};

export type ReceiptRow = { session: string; run: string; tick: number; receipt_ms: number };
export const probeEnabled = new URLSearchParams(location.search).get('acceptance') === '1';
export const probe = {
  rows: [] as BenchRow[],
  receipts: [] as ReceiptRow[],
  interruptions: [] as { interval_ms: number; tick: number; visible: boolean; focused: boolean }[],
  visibility: [] as { at_ms: number; state: string; focused: boolean }[],
  intervals: [] as number[],
  states: [] as { state: string; session: string | null; run: string | null; tick: number | null }[],
  errors: [] as string[],
  lastDrawn: '',
  reset() {
    this.rows = [];
    this.receipts = [];
    this.interruptions = [];
    this.visibility = [];
    this.intervals = [];
    this.states = [];
    this.errors = [];
    this.lastDrawn = '';
  },
};

function mapConnectionState(s: ReturnType<SessionClient['getSnapshot']>['connectionState'], simStatus?: string): string {
  if (s === 'loading') return 'Resynchronizing';
  if (s === 'stale') return 'Stale';
  if (s === 'disconnected') return 'Disconnected';
  if (s === 'unavailable') return 'Standby';
  if (s === 'error') return 'Error';
  if (simStatus === 'RUNNING') return 'Running';
  if (simStatus === 'PAUSED') return 'Paused';
  return 'Connected';
}

export class Feed {
  view: View = {
    status: emptyStatus,
    map: null,
    frame: null,
    metrics: null,
    error: null,
    receivedAt: null,
    browserGaps: 0,
    receiptMs: null,
  };
  private listeners = new Set<() => void>();
  private unsub: (() => void) | null = null;

  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  };

  get = () => this.view;

  start() {
    if (this.unsub) return;
    this.unsub = sessionClient.subscribe(() => {
      const snap = sessionClient.getSnapshot();
      const s = snap.session;
      const status: Status = {
        state: mapConnectionState(snap.connectionState, s?.status),
        fresh: !snap.stale && snap.connectionState === 'connected' && s !== null,
        session_id: s?.session_id ?? null,
        map_id: s?.map_id ?? null,
        run_id: s?.run_id ?? null,
        tick: s?.tick ?? null,
        gaps: snap.gaps,
        rejected: 0,
        received_ms: snap.lastReceivedAtMs,
        heartbeat_age_ms: snap.lastReceivedAtMs ? Math.max(0, Date.now() - snap.lastReceivedAtMs) : null,
        frame_age_ms: snap.latencyMs,
        error: snap.error,
      };
      this.view = {
        ...this.view,
        status,
        error: snap.error,
        receivedAt: snap.lastReceivedAtMs,
        browserGaps: snap.gaps,
        receiptMs: snap.latencyMs,
      };
      for (const fn of this.listeners) fn();
    });
    void sessionClient.start();
  }

  stop() {
    if (this.unsub) {
      this.unsub();
      this.unsub = null;
    }
    sessionClient.dispose();
  }

  retry = () => {
    sessionClient.retry();
  };
}

export const feed = new Feed();
export type { Packet };
