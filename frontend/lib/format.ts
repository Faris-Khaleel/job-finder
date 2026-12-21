export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function relativeTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value).getTime();
  if (Number.isNaN(date)) return "—";
  const delta = Date.now() - date;
  const minutes = Math.round(delta / 60000);
  if (Math.abs(minutes) < 1) return "just now";
  if (Math.abs(minutes) < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (Math.abs(hours) < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  return `${days}d ago`;
}

export function formatDuration(start: string | null, end: string | null): string {
  if (!start) return "—";
  const from = new Date(start).getTime();
  const to = end ? new Date(end).getTime() : Date.now();
  if (Number.isNaN(from) || Number.isNaN(to)) return "—";
  const seconds = Math.max(0, Math.round((to - from) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ${seconds % 60}s`;
}

export function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");
}

export function scoreTone(score: number): "high" | "mid" | "low" {
  if (score >= 70) return "high";
  if (score >= 45) return "mid";
  return "low";
}

export function titleCase(value: string): string {
  return value
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((word) => word[0].toUpperCase() + word.slice(1))
    .join(" ");
}

/**
 * Display helper: a search snippet often reads "Senior QA Manager at Tabby".
 * The company is already its own column, so strip the trailing employer to
 * avoid showing it twice. Stored data is never modified.
 */
export function trimEmployer(
  title: string | null | undefined,
  company: string | null | undefined,
): string {
  if (!title) return "";
  if (!company) return title;
  const escaped = company.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const stripped = title.replace(new RegExp(`\\s+(?:at|@)\\s*${escaped}\\b.*$`, "i"), "").trim();
  return stripped || title;
}

/** Runs used to store "done" after completion; render it as a state, not a stage. */
export function stageLabel(value: string | null | undefined): string {
  if (!value) return "—";
  if (value === "done") return "finished";
  return value.replace(/_/g, " ");
}

export function departmentShort(value: string): string {
  switch (value) {
    case "quality_assurance":
      return "QA";
    case "human_resources":
      return "HR";
    case "engineering":
      return "Engineering";
    case "integration":
      return "Integration";
    case "other":
      return "Other";
    default:
      return titleCase(value);
  }
}

export function formatSalary(
  min: number | null | undefined,
  max: number | null | undefined,
  currency: string | null | undefined,
  interval: string | null | undefined,
): string | null {
  if (min == null && max == null) return null;
  const fmt = (value: number) => value.toLocaleString("en-US", { maximumFractionDigits: 0 });
  const range = min != null && max != null
    ? min === max
      ? fmt(min)
      : `${fmt(min)}–${fmt(max)}`
    : fmt((min ?? max) as number);
  return `${currency ? `${currency} ` : ""}${range}${interval ? ` / ${interval}` : ""}`;
}

export function classificationLabel(value: string | null): string {
  switch (value) {
    case "publicly_published":
      return "Published";
    case "provider_verified":
      return "Verified";
    case "domain_validated":
      return "Domain valid";
    case "catch_all":
      return "Catch-all";
    case "inferred":
      return "Inferred";
    case "invalid":
      return "Invalid";
    case "unavailable":
      return "Unavailable";
    case "unverified":
      return "Unchecked";
    default:
      return value ? titleCase(value) : "No email";
  }
}

/** Display a timestamp in the scheduler timezone (Asia/Dubai). */
export function formatDubai(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Dubai",
    weekday: "short",
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
}

export function recurrenceLabel(recurrence: Record<string, unknown> | null | undefined): string {
  if (!recurrence) return "—";
  const kind = String(recurrence.kind ?? "interval");
  if (kind === "daily") {
    return `Daily at ${String(recurrence.time ?? "02:00")} (Asia/Dubai)`;
  }
  const minutes = Number(recurrence.minutes ?? 0);
  const span =
    minutes >= 60 && minutes % 60 === 0
      ? `every ${minutes / 60}h`
      : `every ${minutes}m`;
  const anchor = recurrence.anchor ? `, anchored ${String(recurrence.anchor)}` : "";
  return `${span}${anchor} (Asia/Dubai)`;
}

export function hoursLabel(value: number | null | undefined): string {
  if (value == null) return "—";
  if (value < 1) return `${Math.round(value * 60)}m`;
  if (value < 48) return `${value.toFixed(1)}h`;
  return `${(value / 24).toFixed(1)}d`;
}

export function timeUntil(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value).getTime();
  if (Number.isNaN(date)) return "—";
  const delta = date - Date.now();
  if (delta <= 0) return relativeTime(value);
  const minutes = Math.round(delta / 60000);
  if (minutes < 60) return `in ${minutes}m`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `in ${hours}h`;
  return `in ${Math.round(hours / 24)}d`;
}
