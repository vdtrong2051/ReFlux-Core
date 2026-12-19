/**
 * Re-exported typed TileQueue matching public/map-preview/tile_queue.mjs
 * (avoids Vite 6 disallowing direct ES imports from public/).
 */

export interface TileQueueStatus {
  active: number;
  bytes: number;
  queued: number;
  peakActive: number;
  peakBytes: number;
  cancelled: number;
  completed: number;
}

interface PendingTask<T> {
  epoch: number;
  estimate: number;
  run: (signal: AbortSignal) => Promise<T>;
  resolve: (value: T | null) => void;
  reject: (err: unknown) => void;
  signal: AbortSignal;
}

export class TileQueue {
  private limit: number;
  private maxBytes: number;
  private active = 0;
  private bytes = 0;
  private peakActive = 0;
  private peakBytes = 0;
  private epoch = 0;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private pending: PendingTask<any>[] = [];
  private controller = new AbortController();
  private cancelled = 0;
  private completed = 0;

  constructor({ limit = 4, maxBytes = 32 * 1024 * 1024 } = {}) {
    if (!Number.isInteger(limit) || limit < 1 || !Number.isFinite(maxBytes) || maxBytes < 1) {
      throw new Error('Invalid queue budget');
    }
    this.limit = limit;
    this.maxBytes = maxBytes;
  }

  begin(): number {
    this.controller.abort();
    this.controller = new AbortController();
    this.epoch += 1;
    for (const x of this.pending.splice(0)) {
      this.cancelled += 1;
      x.resolve(null);
    }
    return this.epoch;
  }

  schedule<T>(
    epoch: number,
    estimate: number,
    run: (signal: AbortSignal) => Promise<T>,
  ): Promise<T | null> {
    if (epoch !== this.epoch) return Promise.resolve(null);
    if (!Number.isFinite(estimate) || estimate < 1 || estimate > this.maxBytes) {
      return Promise.reject(new Error('Tile exceeds configured in-flight byte budget'));
    }
    return new Promise<T | null>((resolve, reject) => {
      this.pending.push({
        epoch,
        estimate,
        run,
        resolve,
        reject,
        signal: this.controller.signal,
      });
      this.pump();
    });
  }

  private pump(): void {
    while (this.active < this.limit && this.pending.length > 0) {
      const x = this.pending[0];
      if (x.epoch !== this.epoch) {
        this.pending.shift();
        this.cancelled += 1;
        x.resolve(null);
        continue;
      }
      if (this.bytes + x.estimate > this.maxBytes) return;
      this.pending.shift();
      this.active += 1;
      this.bytes += x.estimate;
      this.peakActive = Math.max(this.active, this.peakActive);
      this.peakBytes = Math.max(this.bytes, this.peakBytes);
      Promise.resolve()
        .then(() => {
          if (x.signal.aborted) return null;
          return x.run(x.signal);
        })
        .then(
          (value) => {
            if (x.epoch !== this.epoch || x.signal.aborted) {
              this.cancelled += 1;
              x.resolve(null);
            } else {
              this.completed += 1;
              x.resolve(value);
            }
          },
          (err) => {
            if (x.epoch !== this.epoch || x.signal.aborted) {
              this.cancelled += 1;
              x.resolve(null);
            } else {
              x.reject(err);
            }
          },
        )
        .finally(() => {
          this.active -= 1;
          this.bytes -= x.estimate;
          this.pump();
        });
    }
  }

  status(): TileQueueStatus {
    return {
      active: this.active,
      bytes: this.bytes,
      queued: this.pending.length,
      peakActive: this.peakActive,
      peakBytes: this.peakBytes,
      cancelled: this.cancelled,
      completed: this.completed,
    };
  }
}

export function estimateTileBytes(tile: { triangles: number }): number {
  if (!Number.isSafeInteger(tile.triangles) || tile.triangles <= 0) {
    throw new Error('Invalid tile triangle inventory');
  }
  return 8 + 48 * tile.triangles;
}
