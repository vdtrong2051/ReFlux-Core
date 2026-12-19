/**
 * ReFlux S1 — Shared Presentation Primitives (OC-06C.Fix01).
 * Independent of Urban Simulator runtime so Command Center (OC-06E) can reuse directly.
 */

import type { ReactNode } from 'react';
import { Icon, type IconName } from './icons';

export function StatusPill({
  tone,
  label,
  title,
}: {
  tone: 'ok' | 'warn' | 'danger' | 'info' | 'neutral';
  label: string;
  title?: string;
}) {
  return (
    <span className={`rf-status-pill tone-${tone}`} title={title}>
      <span className="rf-status-dot" />
      {label}
    </span>
  );
}

export function LoadingProgress({
  stage,
  percent,
  detail,
}: {
  stage: string;
  percent?: number | null;
  detail?: string | null;
}) {
  const det = typeof percent === 'number' && Number.isFinite(percent);
  return (
    <div className="rf-loading-card" role="status" aria-live="polite">
      <div className="rf-loading-row">
        <strong>{stage}</strong>
        {det && <span>{Math.round(Math.max(0, Math.min(100, percent)))}%</span>}
      </div>
      <div className="rf-u-progress">
        <div
          className={`rf-u-progress-bar${det ? '' : ' indeterminate'}`}
          style={det ? { width: `${Math.max(0, Math.min(100, percent))}%` } : undefined}
        />
      </div>
      {detail && <div className="rf-u-muted" style={{ marginTop: 4 }}>{detail}</div>}
    </div>
  );
}

export function EmptyState({
  icon = 'info',
  title,
  description,
}: {
  icon?: IconName;
  title: string;
  description?: string;
}) {
  return (
    <div className="rf-u-empty">
      <div style={{ display: 'inline-flex', color: 'var(--rf-text-subtle)', marginBottom: 6 }}>
        <Icon name={icon} size={20} />
      </div>
      <div style={{ fontWeight: 600, color: 'var(--rf-text)' }}>{title}</div>
      {description && <div style={{ marginTop: 3 }}>{description}</div>}
    </div>
  );
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = 'Xác nhận',
  cancelLabel = 'Hủy',
  danger = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  message: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  if (!open) return null;
  return (
    <div className="rf-modal-backdrop" role="dialog" aria-modal="true" aria-label={title}>
      <div className="rf-modal-card">
        <h3>{title}</h3>
        <div className="rf-u-muted" style={{ marginBottom: 16 }}>{message}</div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button className="rf-btn" onClick={onCancel}>{cancelLabel}</button>
          <button className={`rf-btn${danger ? ' danger-solid' : ' primary'}`} onClick={onConfirm}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
