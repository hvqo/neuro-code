/** Format ISO timestamps into whisper-quiet relative sidebar labels. */
export function formatRelativeTime(isoTimestamp: string, nowMs: number = Date.now()): string {
  const parsed = Date.parse(isoTimestamp);
  if (Number.isNaN(parsed)) return '';
  const diffSec = Math.max(0, Math.floor((nowMs - parsed) / 1000));
  if (diffSec < 60) return 'now';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 14) return `${diffDay}d`;
  const date = new Date(parsed);
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export function workspaceBasename(fullPath: string): string {
  const trimmed = fullPath.replace(/[\\/]+$/, '');
  if (!trimmed) return fullPath;
  const parts = trimmed.split(/[\\/]/);
  return parts[parts.length - 1] || trimmed;
}
