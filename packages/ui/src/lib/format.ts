/** Number and date formatting for dashboard display (stat tiles, tables, timestamps). */

/**
 * Compact a count for a stat tile: full with thousands separators under 10,000,
 * compact notation (12.9K / 3.4M) at and above it.
 */
export function formatCount(value: number): string {
  if (Math.abs(value) >= 10_000) {
    return new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(
      value,
    );
  }
  return formatCountExact(value);
}

/** Exact count with thousands separators — for progress lines, where 24,900 of 25,091 must stay readable. */
export function formatCountExact(value: number): string {
  return new Intl.NumberFormat('en-US').format(value);
}

/** Compact a dollar amount for a stat tile ($4.2M style above $10,000, exact below). */
export function formatDollars(value: number): string {
  const compact = Math.abs(value) >= 10_000;
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    notation: compact ? 'compact' : 'standard',
    maximumFractionDigits: compact ? 1 : 0,
  }).format(value);
}

/** Format a 0..1 share as a percentage with one decimal (0.264 -> 26.4%). */
export function formatPercent(value: number): string {
  return new Intl.NumberFormat('en-US', {
    style: 'percent',
    maximumFractionDigits: 1,
  }).format(value);
}

/** Render an ISO timestamp (date-time strings from the API) in a short local form. */
export function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}
