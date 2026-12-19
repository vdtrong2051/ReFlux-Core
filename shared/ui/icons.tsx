/**
 * ReFlux S1 — Unified SVG Icon Family (OC-06C.Fix01).
 * Single consistent stroke-based icon set (1.75 stroke width, 16-20px).
 * Zero ASCII, emoji, or Unicode pseudo-icons permitted in production UI.
 */

export type IconName =
  | 'maps'
  | 'setup'
  | 'workspace'
  | 'events'
  | 'infra'
  | 'results'
  | 'play'
  | 'pause'
  | 'stop'
  | 'step'
  | 'reset'
  | 'fullscreen'
  | 'minimize'
  | 'panel'
  | 'layers'
  | 'camera'
  | 'compass'
  | 'target'
  | 'zoomIn'
  | 'zoomOut'
  | 'close'
  | 'chevronLeft'
  | 'chevronRight'
  | 'chevronDown'
  | 'refresh'
  | 'search'
  | 'alert'
  | 'info'
  | 'check'
  | 'follow'
  | 'sliders'
  | 'shield';

export function Icon({
  name,
  size = 16,
  title,
  className,
}: {
  name: IconName;
  size?: number;
  title?: string;
  className?: string;
}) {
  const props = {
    width: size,
    height: size,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.75,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    className,
    'aria-hidden': title ? undefined : true,
    role: title ? ('img' as const) : undefined,
  };
  const label = title ? <title>{title}</title> : null;

  switch (name) {
    case 'maps':
      return <svg {...props}>{label}<path d="M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3V6z" /><path d="M9 3v15M15 6v15" /></svg>;
    case 'setup':
      return <svg {...props}>{label}<circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9L17 7M7 17l-2.1 2.1" /></svg>;
    case 'workspace':
      return <svg {...props}>{label}<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z" /><path d="M4 7.5l8 4.5 8-4.5M12 12v9" /></svg>;
    case 'events':
      return <svg {...props}>{label}<path d="M12 4l9 16H3L12 4z" /><path d="M12 10v4M12 17h.01" /></svg>;
    case 'infra':
      return <svg {...props}>{label}<rect x="3" y="4" width="18" height="6" rx="1.5" /><rect x="3" y="14" width="18" height="6" rx="1.5" /><path d="M7 7h.01M7 17h.01M11 7h6M11 17h6" /></svg>;
    case 'results':
      return <svg {...props}>{label}<path d="M4 20h16" /><path d="M7 20v-7M12 20V6M17 20v-10" /></svg>;
    case 'play':
      return <svg {...props}>{label}<path d="M7 5l12 7-12 7V5z" fill="currentColor" /></svg>;
    case 'pause':
      return <svg {...props}>{label}<rect x="6" y="5" width="4" height="14" rx="1" fill="currentColor" /><rect x="14" y="5" width="4" height="14" rx="1" fill="currentColor" /></svg>;
    case 'stop':
      return <svg {...props}>{label}<rect x="6" y="6" width="12" height="12" rx="1.5" fill="currentColor" /></svg>;
    case 'step':
      return <svg {...props}>{label}<path d="M5 5l10 7-10 7V5z" fill="currentColor" /><path d="M18 5v14" strokeWidth={2.2} /></svg>;
    case 'reset':
      return <svg {...props}>{label}<path d="M4 12a8 8 0 1 0 2.3-5.7L4 8.5" /><path d="M4 4v4.5h4.5" /></svg>;
    case 'fullscreen':
      return <svg {...props}>{label}<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5" /></svg>;
    case 'minimize':
      return <svg {...props}>{label}<path d="M9 4v5H4M15 4v5h5M15 20v-5h5M9 20v-5H4" /></svg>;
    case 'panel':
      return <svg {...props}>{label}<rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /></svg>;
    case 'layers':
      return <svg {...props}>{label}<path d="M12 3l9 5-9 5-9-5 9-5z" /><path d="M3 13l9 5 9-5M3 17l9 5 9-5" /></svg>;
    case 'camera':
      return <svg {...props}>{label}<path d="M3 8a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8z" /><path d="M16 10l5-3v10l-5-3" /></svg>;
    case 'compass':
      return <svg {...props}>{label}<circle cx="12" cy="12" r="9" /><path d="M15.5 8.5l-2 5-5 2 2-5 5-2z" /></svg>;
    case 'target':
      return <svg {...props}>{label}<circle cx="12" cy="12" r="7" /><circle cx="12" cy="12" r="2" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3" /></svg>;
    case 'zoomIn':
      return <svg {...props}>{label}<circle cx="11" cy="11" r="7" /><path d="M20 20l-4.2-4.2M11 8v6M8 11h6" /></svg>;
    case 'zoomOut':
      return <svg {...props}>{label}<circle cx="11" cy="11" r="7" /><path d="M20 20l-4.2-4.2M8 11h6" /></svg>;
    case 'close':
      return <svg {...props}>{label}<path d="M6 6l12 12M18 6L6 18" /></svg>;
    case 'chevronLeft':
      return <svg {...props}>{label}<path d="M15 6l-6 6 6 6" /></svg>;
    case 'chevronRight':
      return <svg {...props}>{label}<path d="M9 6l6 6-6 6" /></svg>;
    case 'chevronDown':
      return <svg {...props}>{label}<path d="M6 9l6 6 6-6" /></svg>;
    case 'refresh':
      return <svg {...props}>{label}<path d="M20 11a8 8 0 0 0-14.5-4.5L3 9M4 13a8 8 0 0 0 14.5 4.5L21 15" /><path d="M3 4v5h5M21 20v-5h-5" /></svg>;
    case 'search':
      return <svg {...props}>{label}<circle cx="11" cy="11" r="7" /><path d="M20 20l-4.2-4.2" /></svg>;
    case 'alert':
      return <svg {...props}>{label}<circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16h.01" /></svg>;
    case 'info':
      return <svg {...props}>{label}<circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 8h.01" /></svg>;
    case 'check':
      return <svg {...props}>{label}<path d="M5 12l5 5 9-10" /></svg>;
    case 'follow':
      return <svg {...props}>{label}<path d="M12 3l3 6 6 1-4.5 4.5 1 6.5L12 18l-5.5 3 1-6.5L3 10l6-1 3-6z" /></svg>;
    case 'sliders':
      return <svg {...props}>{label}<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6" /></svg>;
    case 'shield':
      return <svg {...props}>{label}<path d="M12 3l7 3v5c0 5-3.5 8.5-7 10-3.5-1.5-7-5-7-10V6l7-3z" /><path d="M9 12l2 2 4-4" /></svg>;
    default:
      return <svg {...props}>{label}<circle cx="12" cy="12" r="6" /></svg>;
  }
}
