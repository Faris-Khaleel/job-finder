import Link from "next/link";
import { notFound } from "next/navigation";
import { tryApi } from "@/lib/api";
import type { PersonDetail } from "@/lib/types";
import { classificationLabel, initials, titleCase, trimEmployer } from "@/lib/format";
import {
  ClassificationBadge,
  EmptyState,
  ErrorPanel,
  Meta,
  OutreachBadge,
  PageHeader,
  ReviewBadge,
  Score,
  Time,
} from "@/components/ui";
import { PersonActions } from "@/components/actions";
import { ExternalIcon } from "@/components/icons";

type Breakdown = {
  total?: number;
  department?: number;
  seniority?: number;
  employment?: number;
  geography?: number;
  hiring?: number;
  weights?: Record<string, number>;
  hiring_influence?: string;
  notes?: string[];
};

function Meter({ label, value, max }: { label: string; value: number; max: number }) {
  const width = max ? Math.min(100, (value / max) * 100) : 0;
  return (
    <div className="meter-row">
      <span className="label">{label}</span>
      <span className="progress">
        <span style={{ width: `${width}%` }} />
      </span>
      <span className="value">
        {value.toFixed(1)}/{max}
      </span>
    </div>
  );
}

export default async function PersonDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { data: person, error } = await tryApi<PersonDetail>(`/api/people/${id}`);

  if (!person) {
    if (error?.includes("404")) notFound();
    return (
      <>
        <PageHeader eyebrow="Person" title="Person" />
        <ErrorPanel message={error ?? "Unknown error"} />
      </>
    );
  }

  const breakdown = (person.score_breakdown ?? null) as Breakdown | null;
  const weights = breakdown?.weights ?? {
    department: 30,
    seniority: 25,
    employment: 20,
    geography: 15,
    hiring: 10,
  };
  const emailMethods = person.contact_methods.filter((method) => method.type === "email");
  const best = emailMethods[0] ?? null;

  return (
    <>
      <PageHeader
        eyebrow="Person record"
        title={person.full_name}
        description={
          <>
            {trimEmployer(person.current_title, person.company_name) || "Title unknown"}
            {person.company_name ? (
              <>
                {" · "}
                {person.current_company_id ? (
                  <Link href={`/companies/${person.current_company_id}`} className="link">
                    {person.company_name}
                  </Link>
                ) : (
                  person.company_name
                )}
              </>
            ) : null}
          </>
        }
        actions={<PersonActions personId={person.id} reviewStatus={person.review_status} outreachStatus={person.outreach_status} />}
      />

      <div className="stack">
        <div className="row" style={{ gap: 8 }}>
          <span className="avatar" style={{ width: 38, height: 38, flexBasis: 38, fontSize: 12 }}>
            {initials(person.full_name)}
          </span>
          <span className="chip">{titleCase(person.department)}</span>
          <span className="chip">{titleCase(person.seniority)}</span>
          {person.location_city ? <span className="chip">{person.location_city}</span> : null}
          {person.location_country ? <span className="chip">{person.location_country}</span> : null}
          <span className="chip mono">confidence {person.confidence.toFixed(2)}</span>
          <ReviewBadge status={person.review_status} label="review" />
          <OutreachBadge status={person.outreach_status} label="outreach" />
          {person.suppressed ? <span className="badge bad">suppressed</span> : null}
        </div>

        <div className="cols">
          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Contact methods</h2>
                <span className="mono faint">{person.contact_methods.length}</span>
              </div>
              <div className="card-body">
                {person.contact_methods.length === 0 ? (
                  <EmptyState title="No contact method yet">
                    A guessed address is never exported. Run verification after enrichment.
                  </EmptyState>
                ) : (
                  <div className="stack" style={{ gap: 16 }}>
                    {person.contact_methods.map((method) => (
                      <div key={method.id}>
                        <div className="spread">
                          <div className="row" style={{ gap: 8 }}>
                            <span className="mono" style={{ fontSize: 13.5 }}>
                              {method.value}
                            </span>
                            <ClassificationBadge value={method.classification} />
                            {method.is_public ? <span className="badge neutral">public</span> : null}
                          </div>
                          <span className="mono faint" style={{ fontSize: 10.5 }}>
                            conf {method.confidence.toFixed(2)}
                          </span>
                        </div>
                        <div className="cell-sub" style={{ marginTop: 4 }}>
                          {classificationLabel(method.classification)} · provider{" "}
                          {method.provider ?? "unknown"} · last checked{" "}
                          <Time value={method.last_checked_at} />
                          {method.source_url ? (
                            <>
                              {" "}·{" "}
                              <a className="ext" href={method.source_url} target="_blank" rel="noreferrer">
                                source <ExternalIcon width={9} height={9} />
                              </a>
                            </>
                          ) : null}
                        </div>
                        {method.checks.length > 0 ? (
                          <div className="table-wrap" style={{ marginTop: 7 }}>
                            <table>
                              <thead>
                                <tr>
                                  <th>Check</th>
                                  <th>Result</th>
                                  <th>Detail</th>
                                  <th>When</th>
                                </tr>
                              </thead>
                              <tbody>
                                {method.checks.slice(0, 8).map((check, index) => (
                                  <tr key={`${method.id}-${index}`}>
                                    <td className="mono">{check.check}</td>
                                    <td>
                                      <span
                                        className={`badge ${
                                          check.result === "pass"
                                            ? "ok"
                                            : check.result === "fail"
                                              ? "bad"
                                              : "warn"
                                        }`}
                                      >
                                        {check.result}
                                      </span>
                                    </td>
                                    <td className="dim">{check.detail ?? "—"}</td>
                                    <td className="dim nowrap">
                                      <Time value={check.checked_at} />
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Employment history</h2>
                <span className="mono faint">{person.employment.length}</span>
              </div>
              <div className="card-body">
                {person.employment.length === 0 ? (
                  <p className="faint">No employment rows.</p>
                ) : (
                  <div className="stack" style={{ gap: 14 }}>
                    {person.employment.map((role) => (
                      <div key={role.id} className="spread">
                        <div>
                          <div className="cell-title">{role.title}</div>
                          <div className="cell-sub">
                            {role.department ?? "department unknown"} · {role.seniority ?? "seniority unknown"}
                            {role.is_current ? " · current" : ""}
                          </div>
                          {role.source_url ? (
                            <a className="ext" href={role.source_url} target="_blank" rel="noreferrer">
                              evidence
                            </a>
                          ) : null}
                        </div>
                        <span className="mono faint" style={{ fontSize: 10.5 }}>
                          {role.confidence.toFixed(2)}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Evidence trail</h2>
                <span className="mono faint">{person.evidence.length}</span>
              </div>
              <div className="card-body">
                {person.evidence.length === 0 ? (
                  <p className="faint">No evidence recorded.</p>
                ) : (
                  <div className="evidence">
                    {person.evidence.slice(0, 40).map((row) => (
                      <div className="evidence-item" key={row.id}>
                        <span className="evidence-field">{row.field}</span>
                        <span>
                          {row.value ? (
                            <span>{row.value.length > 240 ? `${row.value.slice(0, 240)}…` : row.value}</span>
                          ) : (
                            <span className="faint">—</span>
                          )}
                          {row.source_url ? (
                            <div>
                              <a className="ext" href={row.source_url} target="_blank" rel="noreferrer">
                                {row.source_url.slice(0, 86)}
                              </a>
                            </div>
                          ) : null}
                        </span>
                        <span className="mono faint conf">{row.confidence.toFixed(2)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </div>

          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Relevance</h2>
                <span className="mono" style={{ fontSize: 18 }}>
                  <Score value={person.relevance_score} />
                </span>
              </div>
              <div className="card-body">
                {breakdown ? (
                  <>
                    <div className="meter-list">
                      <Meter label="Department" value={breakdown.department ?? 0} max={weights.department ?? 30} />
                      <Meter label="Seniority" value={breakdown.seniority ?? 0} max={weights.seniority ?? 25} />
                      <Meter label="Employment" value={breakdown.employment ?? 0} max={weights.employment ?? 20} />
                      <Meter label="Geography" value={breakdown.geography ?? 0} max={weights.geography ?? 15} />
                      <Meter label="Hiring signal" value={breakdown.hiring ?? 0} max={weights.hiring ?? 10} />
                    </div>
                    {breakdown.notes?.filter(Boolean).length ? (
                      <p className="subtle" style={{ marginTop: 14, fontSize: 12 }}>
                        {breakdown.notes.filter(Boolean).join(" · ")}
                      </p>
                    ) : null}
                  </>
                ) : (
                  <p className="faint">
                    {person.relevance_score > 0
                      ? "A score is saved, but no component breakdown was recorded for it."
                      : "Not scored yet. Run the scoring stage."}
                  </p>
                )}
                <div className="notice" style={{ marginTop: 14 }}>
                  Hiring influence: <strong>{person.hiring_influence}</strong>. “Confirmed” requires an open
                  role in the same department; otherwise it stays inferred.
                </div>
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Profiles & identity</h2>
              </div>
              <div className="card-body">
                <Meta
                  items={[
                    ["Best channel", best ? best.value : "—"],
                    ["Classification", best ? classificationLabel(best.classification) : "none"],
                    [
                      "LinkedIn",
                      person.linkedin_url ? (
                        <a className="ext" href={person.linkedin_url} target="_blank" rel="noreferrer">
                          profile <ExternalIcon width={9} height={9} />
                        </a>
                      ) : (
                        "—"
                      ),
                    ],
                    [
                      "Other profiles",
                      person.profiles.length
                        ? person.profiles.map((profile) => (
                            <div key={profile.id}>
                              <a className="ext" href={profile.url} target="_blank" rel="noreferrer">
                                {profile.provider}
                              </a>
                            </div>
                          ))
                        : "—",
                    ],
                    ["Headline", person.headline ?? "—"],
                    ["Discovered", <Time key="d" value={person.discovered_at} />],
                    ["Record id", <span className="mono" key="i">{person.id.slice(0, 12)}…</span>],
                  ]}
                />
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Export status</h2>
              </div>
              <div className="card-body">
                <div className="row" style={{ gap: 8, marginBottom: 10 }}>
                  <ReviewBadge status={person.review_status} label="review" />
                  <OutreachBadge status={person.outreach_status} label="outreach" />
                </div>
                <p className="subtle" style={{ fontSize: 12 }}>
                  A person leaves the system only when a human approves them and their best email is
                  published, provider-verified or domain-validated. Inferred addresses, catch-all
                  matches and unverified addresses stay internal.
                </p>
              </div>
            </section>
          </div>
        </div>
      </div>
    </>
  );
}
