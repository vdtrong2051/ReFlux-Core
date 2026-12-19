/**
 * Shared ReFlux S1 browser session, auth & WebSocket Transport V2 client (OC-06B).
 *
 * Used by both Urban Simulator (/urban) and Command Center (/command).
 * Zero manual token prompt() required; authenticates via loopback HttpOnly cookie bootstrap
 * with X-Reflux-CSRF on all mutating REST requests.
 */

import type {
  AuthPrincipal,
  ChannelName,
  ReliableEventV2,
  RunSession,
  SignalStateV2,
  UavStateV2,
  VehiclePoseV2,
  WsV2Envelope,
} from '../contracts/session_v1';

export type ConnectionState =
  | 'loading'
  | 'connected'
  | 'stale'
  | 'disconnected'
  | 'unavailable'
  | 'error';

export interface ClientSnapshotState {
  connectionState: ConnectionState;
  auth: AuthPrincipal | null;
  session: RunSession | null;
  observation: Record<string, unknown> | null;
  vehicles: Map<string, VehiclePoseV2>;
  signals: Map<string, SignalStateV2>;
  uavs: Map<string, UavStateV2>;
  sensors: Record<string, unknown> | null;
  optimizer: Record<string, unknown> | null;
  coordination: Record<string, unknown> | null;
  events: Record<string, unknown>[];
  reliableEvents: ReliableEventV2[];
  stateSeq: number;
  runId: string | null;
  mapRevision: string | null;
  gaps: number;
  resyncs: number;
  stale: boolean;
  lastReceivedAtMs: number | null;
  latencyMs: number | null;
  error: string | null;
}

export interface SessionClientOptions {
  app: 'urban' | 'command' | 'csgt';
  channels: ChannelName[];
  maxHz?: number;
  staleAfterMs?: number;
  disconnectAfterMs?: number;
  wsPath?: string;
}

function emptyState(): ClientSnapshotState {
  return {
    connectionState: 'loading',
    auth: null,
    session: null,
    observation: null,
    vehicles: new Map(),
    signals: new Map(),
    uavs: new Map(),
    sensors: null,
    optimizer: null,
    coordination: null,
    events: [],
    reliableEvents: [],
    stateSeq: 0,
    runId: null,
    mapRevision: null,
    gaps: 0,
    resyncs: 0,
    stale: false,
    lastReceivedAtMs: null,
    latencyMs: null,
    error: null,
  };
}

export class SessionClient {
  private readonly opts: Required<SessionClientOptions>;
  private state: ClientSnapshotState = emptyState();
  private listeners = new Set<() => void>();
  private socket: WebSocket | null = null;
  private reconnectTimer = 0;
  private watchdogTimer = 0;
  private reconnectAttempt = 0;
  private disposed = true;
  private generation = 0;
  private lastMsgPerf = 0;

  constructor(opts: SessionClientOptions) {
    this.opts = {
      maxHz: 5,
      staleAfterMs: 3000,
      disconnectAfterMs: 6000,
      wsPath: '/ws/session?v=2',
      ...opts,
    };
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): ClientSnapshotState => this.state;

  private emit(patch: Partial<ClientSnapshotState>): void {
    this.state = { ...this.state, ...patch };
    for (const fn of this.listeners) fn();
  }

  async bootstrap(ticket?: string): Promise<AuthPrincipal> {
    const body = ticket ? { app: this.opts.app, ticket } : { app: this.opts.app };
    const r = await fetch('/api/v1/auth/bootstrap', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(5000),
    });
    if (!r.ok) {
      const txt = await r.text();
      throw new Error(`BOOTSTRAP_HTTP_${r.status}: ${txt.slice(0, 120)}`);
    }
    const principal = (await r.json()) as AuthPrincipal;
    this.emit({ auth: principal, error: null });
    return principal;
  }

  async elevate(ticket: string): Promise<AuthPrincipal> {
    const principal = await this.requestJson<AuthPrincipal>('/api/v1/auth/elevate', {
      method: 'POST',
      body: JSON.stringify({ ticket }),
    });
    this.emit({ auth: principal });
    this.requestResync();
    return principal;
  }

  async requestJson<T>(path: string, init?: RequestInit): Promise<T> {
    const method = (init?.method ?? 'GET').toUpperCase();
    const headers = new Headers(init?.headers);
    if (init?.body && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }
    if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && this.state.auth?.csrf_token) {
      headers.set('X-Reflux-CSRF', this.state.auth.csrf_token);
    }
    const r = await fetch(path, {
      ...init,
      method,
      headers,
      credentials: 'same-origin',
      signal: init?.signal ?? AbortSignal.timeout(8000),
    });
    if (!r.ok) {
      const txt = await r.text();
      throw new Error(`HTTP_${r.status}: ${txt.slice(0, 180)}`);
    }
    return (await r.json()) as T;
  }

  async start(): Promise<void> {
    if (!this.disposed) return;
    this.disposed = false;
    this.emit({ connectionState: 'loading', error: null });
    try {
      await this.bootstrap();
    } catch (err) {
      if (!this.disposed) {
        this.emit({ connectionState: 'unavailable', error: String(err) });
      }
      return;
    }
    if (this.disposed) return;
    this.connect();
    this.watchdogTimer = window.setInterval(() => {
      if (this.disposed || !this.lastMsgPerf) return;
      const age = performance.now() - this.lastMsgPerf;
      if (age > this.opts.disconnectAfterMs && this.socket?.readyState === WebSocket.OPEN) {
        this.emit({ connectionState: 'disconnected', stale: true, error: 'WS_HEARTBEAT_TIMEOUT' });
        this.socket.close();
      } else if (age > this.opts.staleAfterMs && !this.state.stale) {
        this.emit({ connectionState: 'stale', stale: true });
      }
    }, 500);
  }

  setChannels(channels: ChannelName[], maxHz?: number): void {
    this.opts.channels = [...channels];
    if (maxHz !== undefined) this.opts.maxHz = maxHz;
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(
        JSON.stringify({
          type: 'subscribe',
          channels: this.opts.channels,
          max_hz: this.opts.maxHz,
        }),
      );
    }
  }

  requestResync(): void {
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify({ type: 'resync' }));
    }
  }

  retry(): void {
    this.dispose();
    void this.start();
  }

  dispose(): void {
    this.disposed = true;
    this.generation += 1;
    window.clearTimeout(this.reconnectTimer);
    window.clearInterval(this.watchdogTimer);
    this.reconnectTimer = 0;
    this.watchdogTimer = 0;
    if (this.socket) {
      this.socket.onopen = null;
      this.socket.onmessage = null;
      this.socket.onerror = null;
      this.socket.onclose = null;
      this.socket.close();
      this.socket = null;
    }
  }

  private connect(): void {
    if (this.disposed) return;
    const g = ++this.generation;
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}${this.opts.wsPath}`);
    this.socket = ws;
    this.lastMsgPerf = performance.now();

    ws.onopen = () => {
      if (g !== this.generation || this.disposed) return;
      this.reconnectAttempt = 0;
      this.lastMsgPerf = performance.now();
      ws.send(
        JSON.stringify({
          type: 'subscribe',
          channels: this.opts.channels,
          max_hz: this.opts.maxHz,
        }),
      );
    };

    ws.onmessage = (evt) => {
      if (g !== this.generation || this.disposed) return;
      this.lastMsgPerf = performance.now();
      try {
        const msg = JSON.parse(String(evt.data)) as WsV2Envelope;
        if (msg.protocol !== 2 || typeof msg.seq !== 'number') {
          throw new Error('INVALID_WS_V2_PROTOCOL');
        }
        this.applyEnvelope(msg);
      } catch (err) {
        this.emit({ connectionState: 'error', stale: true, error: String(err) });
        this.requestResync();
      }
    };

    ws.onerror = () => {
      if (g === this.generation) ws.close();
    };

    ws.onclose = () => {
      if (g !== this.generation || this.disposed) return;
      this.emit({ connectionState: 'disconnected', stale: true });
      const backoff = Math.min(5000, 500 * 2 ** Math.min(this.reconnectAttempt++, 4));
      this.reconnectTimer = window.setTimeout(() => this.connect(), backoff);
    };
  }

  private clearDynamicForIdentityChange(): {
    vehicles: Map<string, VehiclePoseV2>;
    signals: Map<string, SignalStateV2>;
    uavs: Map<string, UavStateV2>;
  } {
    return { vehicles: new Map(), signals: new Map(), uavs: new Map() };
  }

  private applyEnvelope(msg: WsV2Envelope): void {
    const nowMs = Date.now();
    const latencyMs = Math.max(0, nowMs - msg.sent_ms);

    if (msg.kind === 'event') {
      const nextRel = [...this.state.reliableEvents.slice(-127), msg.payload as unknown as ReliableEventV2];
      this.emit({ reliableEvents: nextRel, lastReceivedAtMs: nowMs, latencyMs });
      return;
    }

    if (msg.kind === 'heartbeat') {
      this.emit({
        connectionState: 'connected',
        stale: false,
        lastReceivedAtMs: nowMs,
        latencyMs,
        error: null,
      });
      return;
    }

    if (msg.kind === 'error') {
      this.emit({ connectionState: 'error', error: String(msg.payload?.message ?? 'WS_ERROR') });
      return;
    }

    const identityChanged =
      (this.state.runId !== null && this.state.runId !== msg.run_id) ||
      (this.state.mapRevision !== null && this.state.mapRevision !== msg.map_revision);

    if (msg.kind === 'snapshot' || msg.kind === 'resync_required') {
      const p = msg.payload as Record<string, unknown>;
      const vehicles = new Map<string, VehiclePoseV2>();
      if (Array.isArray(p.traffic)) {
        for (const v of p.traffic as VehiclePoseV2[]) vehicles.set(v.vehicle_id, v);
      }
      const signals = new Map<string, SignalStateV2>();
      if (Array.isArray(p.signals)) {
        for (const s of p.signals as SignalStateV2[]) signals.set(s.signal_id, s);
      }
      const uavs = new Map<string, UavStateV2>();
      if (Array.isArray(p.uavs)) {
        for (const u of p.uavs as UavStateV2[]) uavs.set(u.uav_id, u);
      }
      this.emit({
        connectionState: 'connected',
        stale: false,
        session: (p.session as RunSession) ?? this.state.session,
        observation: (p.observation as Record<string, unknown>) ?? this.state.observation,
        vehicles,
        signals,
        uavs,
        sensors: p.sensors !== undefined ? (p.sensors as Record<string, unknown>) : this.state.sensors,
        optimizer: p.optimizer !== undefined ? (p.optimizer as Record<string, unknown>) : this.state.optimizer,
        coordination: p.coordination !== undefined ? (p.coordination as Record<string, unknown>) : this.state.coordination,
        events: Array.isArray(p.events) ? (p.events as Record<string, unknown>[]) : this.state.events,
        stateSeq: msg.seq,
        runId: msg.run_id,
        mapRevision: msg.map_revision,
        resyncs: this.state.resyncs + (msg.kind === 'resync_required' ? 1 : 0),
        lastReceivedAtMs: nowMs,
        latencyMs,
        error: null,
      });
      return;
    }

    // Strict delta guard: base_seq must match stateSeq and run/map identity must match.
    if (identityChanged || msg.base_seq !== this.state.stateSeq) {
      this.emit({
        gaps: this.state.gaps + 1,
        resyncs: this.state.resyncs + 1,
        ...(identityChanged ? this.clearDynamicForIdentityChange() : {}),
      });
      this.requestResync();
      return;
    }

    const p = msg.payload as Record<string, unknown>;
    const vehicles = new Map(this.state.vehicles);
    const tDelta = p.traffic as { upsert?: VehiclePoseV2[]; removed?: string[] } | undefined;
    if (tDelta) {
      for (const vid of tDelta.removed ?? []) vehicles.delete(vid);
      for (const v of tDelta.upsert ?? []) vehicles.set(v.vehicle_id, v);
    }

    const signals = new Map(this.state.signals);
    const sDelta = p.signals as { upsert?: SignalStateV2[]; removed?: string[] } | undefined;
    if (sDelta) {
      for (const sid of sDelta.removed ?? []) signals.delete(sid);
      for (const s of sDelta.upsert ?? []) signals.set(s.signal_id, s);
    }

    const uavs = new Map(this.state.uavs);
    const uDelta = p.uavs as { upsert?: UavStateV2[]; removed?: string[] } | undefined;
    if (uDelta) {
      for (const uid of uDelta.removed ?? []) uavs.delete(uid);
      for (const u of uDelta.upsert ?? []) uavs.set(u.uav_id, u);
    }

    const addedEvents = Array.isArray(p.events) ? (p.events as Record<string, unknown>[]) : [];
    const mergedEvents = addedEvents.length
      ? [...this.state.events, ...addedEvents].slice(-128)
      : this.state.events;

    this.emit({
      connectionState: 'connected',
      stale: false,
      session: (p.session as RunSession) ?? this.state.session,
      vehicles,
      signals,
      uavs,
      sensors: p.sensors !== undefined ? (p.sensors as Record<string, unknown>) : this.state.sensors,
      optimizer: p.optimizer !== undefined ? (p.optimizer as Record<string, unknown>) : this.state.optimizer,
      coordination: p.coordination !== undefined ? (p.coordination as Record<string, unknown>) : this.state.coordination,
      events: mergedEvents,
      stateSeq: msg.seq,
      lastReceivedAtMs: nowMs,
      latencyMs,
      error: null,
    });
  }
}
