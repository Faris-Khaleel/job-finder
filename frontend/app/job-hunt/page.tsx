import { tryApi } from "@/lib/api";
import type { JobHuntReport } from "@/lib/types";
import { ErrorPanel, PageHeader, StatCard, Time } from "@/components/ui";
import { ExternalIcon } from "@/components/icons";

function ExtLink({ href, label, context }: { href: string; label?: string; context?: string }) {
  const text = label ?? "open";
  return (
    <a
      className="ext"
      href={href}
      target="_blank"
      rel="noreferrer"
      aria-label={context ? `${context} — ${text} (opens in a new tab)` : `${text} (opens in a new tab)`}
    >
      {text} <ExternalIcon width={9} height={9} />
    </a>
  );
}

function ConfidenceBadge({ value }: { value: string }) {
  const tone = value.toLowerCase().startsWith("high")
    ? "ok"
    : value.toLowerCase().startsWith("medium")
      ? "warn"
      : "neutral";
  return <span className={`badge ${tone}`}>{value}</span>;
}

export default async function JobHuntPage() {
  const { data, error } = await tryApi<JobHuntReport>("/api/job-hunt");

  if (!data) {
    return (
      <>
        <PageHeader eyebrow="Firecrawl Alexandria" title="Job hunt" />
        <ErrorPanel message={error ?? "Unknown error"} />
      </>
    );
  }

  const s = data.summary;
  const bench = data.salary_benchmark;

  return (
    <>
      <PageHeader
        eyebrow="Firecrawl Alexandria · CV-tuned search"
        title={data.profile.name ? `Job hunt — ${data.profile.name}` : "Job hunt"}
        description={
          <>
            Jobs, hiring executives, recent activity and outreach drafts for {data.profile.location}, last{" "}
            {data.campaign.posted_within_days} days.{" "}
            <span className="faint">
              As of <Time value={data.generated_at} /> · {data.source}
            </span>
          </>
        }
      />

      <div className="stack">
        {error ? <ErrorPanel message={error} /> : null}

        <div className="grid-stats">
          <StatCard
            label="Strong fits"
            value={s.strong_fits}
            foot={`${data.campaign.unique_after_merge} unique postings merged`}
            accent
          />
          <StatCard
            label="Best paying known"
            value={s.best_paying_known}
            foot="only 1 posting disclosed pay"
          />
          <StatCard label="Target companies" value={s.companies} foot="with named hire owners" />
          <StatCard label="Executives" value={s.executives} foot="2 per company" />
          <StatCard
            label="Verified emails"
            value={s.verified_emails ?? "—"}
            foot="lookup failed (429) — not a zero"
          />
        </div>

        <section className="card">
          <div className="card-head">
            <h2>Resume profile used</h2>
            <span className="mono faint">
              {data.credits_used} credits used · {data.credits_remaining} remaining
            </span>
          </div>
          <div className="card-body">
            <div className="cell-title" style={{ fontSize: 15 }}>
              {data.profile.headline}
            </div>
            <p className="subtle" style={{ margin: "8px 0 12px" }}>
              {data.profile.summary}
            </p>
            <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
              {data.profile.strengths.map((item) => (
                <span className="chip" key={item}>
                  {item}
                </span>
              ))}
            </div>
            <div className="cell-sub" style={{ marginTop: 12 }}>
              Target titles searched:
            </div>
            <div className="row" style={{ flexWrap: "wrap", gap: 6, marginTop: 6 }}>
              {data.profile.target_titles.map((item) => (
                <span className="chip" key={item}>
                  {item}
                </span>
              ))}
            </div>
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Strong fits</h2>
            <span className="mono faint">up to 10 · shortlisted &amp; ordered by judgement</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th className="num">#</th>
                  <th>Company</th>
                  <th>Role</th>
                  <th>Location</th>
                  <th>Salary</th>
                  <th>Posted</th>
                  <th>Why you fit</th>
                  <th>Link</th>
                </tr>
              </thead>
              <tbody>
                {data.strong_fits.map((fit) => (
                  <tr key={`${fit.company}-${fit.role}-${fit.rank}`}>
                    <td className="num">{fit.rank}</td>
                    <td>
                      <span className="cell-title">{fit.company}</span>
                    </td>
                    <td>
                      <span className="cell-title">{fit.role}</span>
                    </td>
                    <td className="dim nowrap">{fit.location}</td>
                    <td>
                      {fit.salary.toLowerCase().includes("not published") ? (
                        <span className="dim">not published</span>
                      ) : (
                        <span className="badge warn">{fit.salary}</span>
                      )}
                    </td>
                    <td className="dim nowrap">{fit.posted}</td>
                    <td style={{ maxWidth: 380 }}>{fit.why}</td>
                    <td className="nowrap">
                      <ExtLink
                        href={fit.link}
                        label="posting"
                        context={`${fit.role} at ${fit.company}`}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <div className="cols">
          <section className="card">
            <div className="card-head">
              <h2>Best paying fits</h2>
              <span className="mono faint">Hirebase salary-sorted search</span>
            </div>
            <div className="card-body">
              <p className="subtle" style={{ marginTop: 0 }}>
                {data.best_paying_note}
              </p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Company</th>
                      <th>Role</th>
                      <th>Salary</th>
                      <th>Posted</th>
                      <th>Link</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.best_paying.map((row) => (
                      <tr key={`${row.company}-${row.role}`}>
                        <td>
                          <span className="cell-title">{row.company}</span>
                          <div className="cell-sub">{row.location}</div>
                        </td>
                        <td>{row.role}</td>
                        <td>
                          <span className="badge warn">{row.salary}</span>
                        </td>
                        <td className="dim nowrap">{row.posted}</td>
                        <td>
                          <ExtLink
                            href={row.link}
                            label="posting"
                            context={`${row.role} at ${row.company}`}
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>Salary benchmark — not usable</h2>
              <span className="badge bad">{bench.confidence_grade}</span>
            </div>
            <div className="card-body">
              <div className="cell-title">
                {bench.role} ·{" "}
                <ExtLink href={bench.job_link} label="posting" context={bench.role} />
              </div>
              <div className="notice" style={{ marginTop: 10 }}>
                <strong>Do not use these figures to negotiate.</strong> {bench.sample_note}
              </div>
              <div className="cell-sub" style={{ marginTop: 10 }}>
                Confidence: {bench.confidence_label} · {bench.sample_size} salary observations
              </div>
              <details style={{ marginTop: 10 }}>
                <summary className="subtle" style={{ cursor: "pointer", fontSize: 12 }}>
                  Raw provider output (unreliable)
                </summary>
                <dl className="kv" style={{ marginTop: 8, opacity: 0.75 }}>
                  <dt>Median (p50)</dt>
                  <dd className="mono">{bench.median}</dd>
                  <dt>25th percentile</dt>
                  <dd className="mono">{bench.p25}</dd>
                  <dt>75th percentile</dt>
                  <dd className="mono">{bench.p75}</dd>
                </dl>
              </details>
              <ul className="hunt-list">
                {bench.reasons.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
              <div className="notice" style={{ marginTop: 12 }}>
                {bench.takeaway}
              </div>
            </div>
          </section>
        </div>

        <section className="card">
          <div className="card-head">
            <h2>Top 3 companies — who owns the hire</h2>
            <span className="mono faint">2 executives per company</span>
          </div>
          <div className="card-body stack">
            {data.companies.map((company) => (
              <div key={company.name} className="hunt-company">
                <div className="spread" style={{ alignItems: "flex-start", gap: 12 }}>
                  <div>
                    <div className="cell-title" style={{ fontSize: 15 }}>
                      {company.name} <span className="mono faint">{company.domain}</span>
                    </div>
                    <div className="cell-sub">
                      Target role: {company.role} ·{" "}
                      <ExtLink
                        href={company.role_link}
                        label="posting"
                        context={`${company.role} at ${company.name}`}
                      />
                    </div>
                  </div>
                </div>
                <div className="table-wrap" style={{ marginTop: 10 }}>
                  <table>
                    <thead>
                      <tr>
                        <th>Executive</th>
                        <th>Title</th>
                        <th>Owns hire</th>
                        <th>Email status</th>
                        <th>LinkedIn</th>
                      </tr>
                    </thead>
                    <tbody>
                      {company.people.map((person) => (
                        <tr key={person.name}>
                          <td>
                            <span className="cell-title">{person.name}</span>
                          </td>
                          <td>{person.title}</td>
                          <td style={{ maxWidth: 330 }}>
                            <ConfidenceBadge value={`${person.confidence} · ${person.confidence_pct}%`} />
                            <div className="cell-sub">{person.ownership}</div>
                          </td>
                          <td style={{ maxWidth: 260 }}>
                            <span className="badge neutral">{person.email_verified}</span>
                            {person.email_notes ? (
                              <div className="cell-sub">{person.email_notes}</div>
                            ) : null}
                          </td>
                          <td className="nowrap">
                            <ExtLink
                              href={person.linkedin}
                              label="profile"
                              context={`${person.name} on LinkedIn`}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="subtle" style={{ margin: "10px 0 0", fontSize: 12 }}>
                  {company.note}
                </p>
              </div>
            ))}
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Executive activity</h2>
            <span className="mono faint">
              as of {data.generated_at.slice(0, 10)} · LinkedIn · X · talks · podcasts · blogs · company news
            </span>
          </div>
          <div className="card-body stack">
            {data.activity.map((act) => (
              <div key={`${act.company}-${act.person}`} className="hunt-exec">
                <div className="spread" style={{ alignItems: "flex-start", gap: 12 }}>
                  <div>
                    <span className="cell-title" style={{ fontSize: 14 }}>
                      {act.person}
                    </span>
                    <span className="dim"> · {act.title}, {act.company}</span>
                  </div>
                  <div className="row" style={{ gap: 6 }}>
                    <span className={`badge ${act.recent_90d ? "ok" : "warn"}`}>
                      {act.recent_90d ? "active in 90 days" : "no own post in 90 days"}
                    </span>
                    <ExtLink
                      href={act.linkedin}
                      label="LinkedIn"
                      context={`${act.person} on LinkedIn`}
                    />
                  </div>
                </div>
                <div className="cell-sub" style={{ marginTop: 6 }}>
                  {act.recent_note}
                </div>
                {act.newest_own ? (
                  <div className="hunt-newest">
                    <span className="badge neutral">
                      {act.recent_90d ? "latest own post" : "newest own post"} · {act.newest_own.date}
                    </span>{" "}
                    <span>{act.newest_own.text}</span>{" "}
                    <ExtLink
                      href={act.newest_own.url}
                      label="source"
                      context={`${act.person} — ${act.newest_own.date}`}
                    />
                    {act.newest_own.note ? (
                      <div className="cell-sub">{act.newest_own.note}</div>
                    ) : null}
                  </div>
                ) : null}
                {act.items.length ? (
                  <ul className="hunt-list">
                    {act.items.map((item) => (
                      <li key={`${item.date}-${item.url}`}>
                        <span className={`badge ${item.company_news ? "neutral" : "info"}`}>
                          {item.company_news ? `company news · ${item.kind}` : item.kind}
                        </span>{" "}
                        <span className="mono faint">{item.date}</span> · {item.text}{" "}
                        <ExtLink
                          href={item.url}
                          label="link"
                          context={`${act.person} — ${item.text}`}
                        />
                      </li>
                    ))}
                  </ul>
                ) : null}
                <div className="hunt-meta">
                  {act.x ? (
                    <div>
                      <span className="mono faint">X:</span> {act.x}
                    </div>
                  ) : null}
                  {act.talks ? (
                    <div>
                      <span className="mono faint">Talks / articles:</span> {act.talks}
                    </div>
                  ) : null}
                  <div>
                    <span className="mono faint">Opt-out / do-not-contact:</span> {act.opt_out}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Outreach drafts</h2>
            <span className="mono faint">short · tied to a dated hook · nothing sent</span>
          </div>
          <div className="card-body stack">
            {data.drafts.map((draft) => (
              <div key={`${draft.company}-${draft.person}`} className="hunt-draft">
                <div className="spread" style={{ alignItems: "flex-start", gap: 12 }}>
                  <div>
                    <span className="cell-title" style={{ fontSize: 14 }}>
                      {draft.person}
                    </span>
                    <span className="dim"> · {draft.title}, {draft.company}</span>
                  </div>
                  <span className={`badge ${draft.hook_stale ? "warn" : "ok"}`}>
                    hook: {draft.hook_date}
                    {draft.hook_stale ? ` · ${draft.hook_age_days}d old` : ""}
                  </span>
                </div>
                <div className="cell-sub" style={{ marginTop: 4 }}>
                  {draft.hook_source}
                </div>
                <div className="draft-subject">
                  <span className="mono faint">Subject:</span> {draft.subject}
                </div>
                <pre className="draft-body">{draft.body}</pre>
              </div>
            ))}
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Search method & exclusions</h2>
          </div>
          <div className="card-body">
            <p className="subtle" style={{ marginTop: 0 }}>
              {data.campaign.note}
            </p>
            <div className="cell-sub">
              Raw rows: Hirebase {data.campaign.raw_hirebase_rows} · BlitzAPI{" "}
              {data.campaign.raw_blitzapi_rows} · merged {data.campaign.unique_after_merge}
            </div>
            <div className="cell-sub" style={{ marginTop: 6 }}>
              Recruiters/staffing firms skipped: {data.campaign.recruiters_skipped.join(", ")}.
            </div>
            <div className="notice" style={{ marginTop: 12 }}>
              The verified-email lookup did not complete: Firecrawl&apos;s{" "}
              <span className="mono">people_company_enrich</span> email waterfall returned HTTP 429
              for all six people. A failed lookup is not a verified zero. Unverified leads are
              labelled and must not be treated as confirmed mailboxes. Nothing here is sent
              automatically.
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
