export function Icon({ name, size = 15 }: { name: string; size?: number }) {
  const s = { width: size, height: size, viewBox: '0 0 20 20', fill: 'none', stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const };
  switch (name) {
    case 'maps':
      return <svg {...s}><path d="M2.5 5l5-2 5 2 5-2v12l-5 2-5-2-5 2V5z" /><path d="M7.5 3v12M12.5 5v12" /></svg>;
    case 'setup':
      return <svg {...s}><circle cx="10" cy="10" r="3" /><path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" /></svg>;
    case 'workspace':
      return <svg {...s}><path d="M10 2.5L17 6.5v7L10 17.5 3 13.5v-7L10 2.5z" /><path d="M3 6.5l7 4 7-4M10 10.5v7" /></svg>;
    case 'events':
      return <svg {...s}><path d="M10 3l7.5 13.5h-15L10 3z" /><path d="M10 8.2v3.8M10 14.3h.01" /></svg>;
    case 'infra':
      return <svg {...s}><rect x="3" y="3.5" width="14" height="5" rx="1" /><rect x="3" y="11.5" width="14" height="5" rx="1" /><circle cx="6.2" cy="6" r=".8" fill="currentColor" /><circle cx="6.2" cy="14" r=".8" fill="currentColor" /></svg>;
    case 'results':
      return <svg {...s}><path d="M3 16.5h14" /><path d="M6 16.5V10M10 16.5V5.5M14 16.5V8.5" /></svg>;
    case 'play':
      return <svg {...s}><path d="M6 4.5l10 5.5-10 5.5v-11z" fill="currentColor" /></svg>;
    case 'pause':
      return <svg {...s}><path d="M6.5 4.5h2.5v11H6.5zM11 4.5h2.5v11H11z" fill="currentColor" /></svg>;
    case 'stop':
      return <svg {...s}><rect x="5" y="5" width="10" height="10" rx="1" fill="currentColor" /></svg>;
    case 'step':
      return <svg {...s}><path d="M5 4.5l7 5.5-7 5.5v-11z" fill="currentColor" /><path d="M14.5 4.5v11" /></svg>;
    case 'reset':
      return <svg {...s}><path d="M4 10a6 6 0 101.8-4.3L3.5 8" /><path d="M3.5 3.5V8H8" /></svg>;
    case 'fullscreen':
      return <svg {...s}><path d="M3 7.5V3h4.5M12.5 3H17v4.5M17 12.5V17h-4.5M7.5 17H3v-4.5" /></svg>;
    case 'panel':
      return <svg {...s}><rect x="2.5" y="3.5" width="15" height="13" rx="1.5" /><path d="M7.5 3.5v13" /></svg>;
    default:
      return <svg {...s}><circle cx="10" cy="10" r="6" /></svg>;
  }
}
