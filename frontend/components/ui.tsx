import Link from "next/link";
import type { ReactNode } from "react";
import { formatDateTime, scoreTone, titleCase } from "@/lib/format";

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow?: string;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div>
        {eyebrow ? <div className="eyebrow">{eyebrow}</div> : null}
        <h1>{title}</h1>
        {description ? <p className="subtle" style={{ margin: "8px 0 0" }}>{description}</p> : null}
      </div>
      {actions ? <div className="row">{actions}</div> : null}
    </header>
  );
}

export function StatCard({
  label,
  value,
  foot,
  accent = false,
  hint,
}: {
  label: string;
  value: ReactNode;
  foot?: ReactNode;
  accent?: boolean;
  hint?: string;
}) {
  return (
    <div className={`card stat${accent ? " accent" : ""}`}>
      <div className="stat-label">
        <span>{label}</span>
        {hint ? <span title={hint}>ⓘ</span> : null}
      </div>
      <div className="stat-value">{value}</div>
      {foot ? <div className="stat-foot">{foot}</div> : null}
    </div>
  );
}

export function Score({ value }: { value: number }) {
  const tone = scoreTone(value);
  return (
    <div className="score">
      <span className="score-track">
        <span className={`score-fill ${tone}`} style={{ width: `${Math.min(100, Math.max(0, value))}%` }} />
      </span>
      <span className="score-value">{Math.round(value)}</span>
    </div>
  );
}

export function ReviewBadge({ status, label }: { status: string; label?: string }) {
  const tone =
    status === "approved"
      ? "ok"
      : status === "rejected"
        ? "bad"
        : status === "needs_review"
          ? "warn"
          : "neutral";
  return (
    <span className={`badge ${tone}`}>
      {label ? <span className="badge-prefix">{label}</span> : null}
      {status.replace("_", " ")}
    </span>
  );
}

export function OutreachBadge({ status, label }: { status: string; label?: string }) {
  const tone =
    status === "approved"
      ? "ok"
      : status === "suppressed"
        ? "bad"
        : status === "needs_review"
          ? "warn"
          : "neutral";
  return (
    <span className={`badge ${tone}`}>
      {label ? <span className="badge-prefix">{label}</span> : null}
      {status.replace("_", " ")}
    </span>
  );
}

export function ClassificationBadge({ value }: { value: string | null }) {
  if (!value) return <span className="badge neutral">no email</span>;
  const tone =
    value === "publicly_published"
      ? "ok"
      : value === "provider_verified"
        ? "info"
        : value === "domain_validated"
          ? "violet"
          : value === "catch_all"
            ? "warn"
            : value === "invalid" || value === "unavailable"
              ? "bad"
              : "neutral";
  const label =
    value === "publicly_published"
      ? "published"
      : value === "provider_verified"
        ? "verified"
        : value === "domain_validated"
          ? "domain valid"
          : value.replace("_", " ");
  return <span className={`badge ${tone}`}>{label}</span>;
}

export function RunBadge({ status }: { status: string }) {
  const tone =
    status === "completed"
      ? "ok"
      : status === "running"
        ? "info"
        : status === "failed"
          ? "bad"
          : status === "cancelled"
            ? "neutral"
            : "warn";
  return (
    <span className={`badge ${tone}`}>
      {status === "running" ? <span className="health-dot up" /> : null}
      {status}
    </span>
  );
}

export function ApplicationStatusBadge({ status }: { status: string }) {
  const tone =
    status === "offer_received" || status === "interview_scheduled"
      ? "ok"
      : status === "applied" || status === "contacted_recruiter"
        ? "info"
        : status === "follow_up_required" || status === "ready_to_apply" || status === "shortlisted"
          ? "warn"
          : status === "rejected" || status === "not_relevant"
            ? "bad"
            : status === "expired" || status === "closed"
              ? "neutral"
              : "violet";
  return <span className={`badge ${tone}`}>{status.replace(/_/g, " ")}</span>;
}

export function RoleBadge({ role }: { role: string }) {
  const tone =
    role === "hiring_manager"
      ? "ok"
      : role === "internal_recruiter"
        ? "info"
        : role === "agency_recruiter"
          ? "violet"
          : "neutral";
  return <span className={`badge ${tone}`}>{role.replace(/_/g, " ")}</span>;
}

export function ErrorPanel({ message }: { message: string }) {
  const offline = message.startsWith("Cannot reach the API");
  return (
    <div className="alert" role="alert">
      <strong>{offline ? "API unavailable." : "Request failed."}</strong> {message}
      {offline ? (
        <div className="faint" style={{ marginTop: 6 }}>
          Start the backend with <span className="mono">leadforge serve</span>, or set{" "}
          <span className="mono">LEADFORGE_API_URL</span>.
        </div>
      ) : null}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children}
    </div>
  );
}

export function Pagination({
  basePath,
  params,
  page,
  pageSize,
  total,
}: {
  basePath: string;
  params: Record<string, string | undefined>;
  page: number;
  pageSize: number;
  total: number;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const href = (target: number) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value && key !== "page") query.set(key, value);
    }
    if (target > 1) query.set("page", String(target));
    const suffix = query.toString();
    return suffix ? `${basePath}?${suffix}` : basePath;
  };
  return (
    <div className="pagination">
      <span>
        Page {page} of {pages} · {total.toLocaleString()} record{total === 1 ? "" : "s"}
      </span>
      <span className="row" style={{ gap: 6 }}>
        {page > 1 ? (
          <Link className="button ghost small" href={href(page - 1)}>
            ← Prev
          </Link>
        ) : null}
        {page < pages ? (
          <Link className="button ghost small" href={href(page + 1)}>
            Next →
          </Link>
        ) : null}
      </span>
    </div>
  );
}

export function ProviderDot({ healthy, enabled }: { healthy: boolean; enabled: boolean }) {
  return <span className={`health-dot ${!enabled ? "off" : healthy ? "up" : "down"}`} />;
}

export function Meta({ items }: { items: Array<[string, ReactNode]> }) {
  return (
    <dl className="kv">
      {items.map(([label, value]) => (
        <div key={label} style={{ display: "contents" }}>
          <dt>{label}</dt>
          <dd>{value ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Time({ value }: { value: string | null | undefined }) {
  return <span title={value ?? undefined}>{formatDateTime(value)}</span>;
}

export function TitleCase({ value }: { value: string }) {
  return <>{titleCase(value)}</>;
}
