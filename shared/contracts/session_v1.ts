/** Shared S1 session wire contract. No native traffic fields in observation projection. */
export type SessionStatus = 'READY' | 'RUNNING' | 'PAUSED' | 'STOPPED' | 'FAILED';
export interface RunSession {
  schema_version: 1; session_id: string; run_id: string | null; scenario_id: string;
  map_id: string; map_revision: string; map_hash: string; geometry_hash: string;
  network_hash: string; seed: number; tick: number; step_ms: number;
  simulation_ms: number; status: SessionStatus; playback_rate: number;
}
export interface SessionEvent {
  schema_version: 1; run_id: string | null; seq: number; kind: string; tick: number; payload: Record<string, unknown>;
}
export interface ObservationView {
  schema_version: 1; session: RunSession; observation: { status: 'UNAVAILABLE' | 'AVAILABLE'; [key: string]: unknown }; events: SessionEvent[];
}
export interface TruthView extends ObservationView {
  traffic: { simulation_ms: number; vehicles: unknown[]; signals: unknown[]; departed: string[]; arrived: string[]; unavailable: string[]; min_expected: number } | null;
}
export function validateView(raw: unknown, audience: 'truth' | 'observation'): ObservationView | TruthView {
  if (typeof raw !== 'object' || raw === null) throw new Error('INVALID_VIEW');
  const v = raw as TruthView;
  const s = v.session;
  const id = (value: unknown): value is string => typeof value === 'string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(value);
  const hash = (value: unknown): value is string => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
  if (v.schema_version !== 1 || !s || s.schema_version !== 1 || !id(s.session_id) || !id(s.map_id) || !id(s.scenario_id) || !id(s.map_revision) ||
      (s.run_id !== null && !id(s.run_id)) || ![s.map_hash,s.geometry_hash,s.network_hash].every(hash) ||
      ![s.tick,s.step_ms,s.simulation_ms,s.seed].every(x => Number.isSafeInteger(x) && x>=0) || s.step_ms<1 || s.step_ms>1000 || s.seed>2147483647 ||
      s.tick*s.step_ms !== s.simulation_ms || !['READY','RUNNING','PAUSED','STOPPED','FAILED'].includes(s.status) ||
      (['RUNNING','PAUSED'].includes(s.status) && s.run_id===null) || !Number.isFinite(s.playback_rate) || s.playback_rate<0.25 || s.playback_rate>8 ||
      !Array.isArray(v.events) || v.events.some(e => e.run_id!==s.run_id) || !v.observation || !['AVAILABLE','UNAVAILABLE'].includes(v.observation.status)) throw new Error('INVALID_SESSION');
  if ((audience==='truth') !== Object.prototype.hasOwnProperty.call(v,'traffic')) throw new Error('AUDIENCE_MISMATCH');
  if (audience==='truth' && v.traffic!==null && (!Array.isArray(v.traffic.vehicles) || !Array.isArray(v.traffic.signals) || v.traffic.simulation_ms!==s.simulation_ms)) throw new Error('INVALID_TRAFFIC');
  return v;
}
