import Link from "next/link";
import { notFound } from "next/navigation";
import { tryApi } from "@/lib/api";
import type { Campaign, CampaignContact } from "@/lib/types";
import { formatDateTime, initials, titleCase } from "@/lib/format";
import {
  ClassificationBadge,
  EmptyState,
  ErrorPanel,
  OutreachBadge,
  PageHeader,
  ReviewBadge,
  Score,
  Time,
} from "@/components/ui";
import { RunButton } from "@/components/actions";

export default async function CampaignDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const [campaignResult, contactsResult] = await Promise.all([
    tryApi<Campaign>(`/api/campaigns/${id}`),
    tryApi<CampaignContact[]>(`/api/campaigns/${id}/contacts`),
  ]);

  if (!campaignResult.data) {
    if (campaignResult.status === 404) notFound();
    return (
      <>
        <PageHeader eyebrow="Campaign" title="Campaign" />
        <ErrorPanel message={campaignResult.error ?? "Unknown error"} />
      </>
    );
  }

  const campaign = campaignResult.data;
  const contacts = contactsResult.data ?? [];

  return (
    <>
      <PageHeader
        eyebrow="Campaign"
        title={campaign.name}
        description={campaign.description ?? undefined}
        actions={
          <>
            <a
              className="button secondary"
              href={`/api/proxy/export/approved?format=csv&campaign_id=${campaign.id}`}
            >
              Export approved
            </a>
            <RunButton
              path={`/campaigns/${campaign.id}/discover-jobs`}
              label="Discover jobs"
              variant="secondary"
            />
            <RunButton path={`/campaigns/${campaign.id}/run`} label="Run discovery" />
          </>
        }
      />

      <div className="stack">
        <div className="grid-stats">
          <div className="card stat">
            <div className="stat-label">Contacts selected</div>
            <div className="stat-value">{contacts.length}</div>
            <div className="stat-foot">{campaign.contacts_per_company} requested per company</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Max companies</div>
            <div className="stat-value">{campaign.max_companies}</div>
            <div className="stat-foot">{campaign.target_country}</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Min confidence</div>
            <div className="stat-value">{campaign.min_confidence.toFixed(2)}</div>
            <div className="stat-foot">records below stay in review</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Last run</div>
            <div className="stat-value" style={{ fontSize: 20 }}>
              {campaign.last_run_at ? formatDateTime(campaign.last_run_at) : "never"}
            </div>
            <div className="stat-foot">
              <Link className="link" href="/runs">
                view runs
              </Link>
            </div>
          </div>
        </div>

        <section className="card">
          <div className="card-head">
            <h2>Campaign contacts</h2>
            <span className="mono faint">ranked by relevance</span>
          </div>
          {contactsResult.error ? (
            <div className="card-body">
              <ErrorPanel message={contactsResult.error} />
            </div>
          ) : contacts.length === 0 ? (
            <div className="card-body">
              <EmptyState title="No contacts selected yet">
                Run the campaign. The scoring stage fills this list with the strongest people per
                company.
              </EmptyState>
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th className="num">#</th>
                    <th>Person</th>
                    <th>Company</th>
                    <th>Department</th>
                    <th>Email</th>
                    <th className="num">Score</th>
                    <th>Review</th>
                    <th>Outreach</th>
                  </tr>
                </thead>
                <tbody>
                  {contacts.map((contact) => (
                    <tr key={`${contact.person.id}-${contact.rank}`}>
                      <td className="num faint">{contact.rank ?? "—"}</td>
                      <td>
                        <div className="cell-main">
                          <span className="avatar">{initials(contact.person.full_name)}</span>
                          <span>
                            <Link href={`/people/${contact.person.id}`} className="link cell-title">
                              {contact.person.full_name}
                            </Link>
                            <div className="cell-sub">{contact.person.current_title ?? "—"}</div>
                          </span>
                        </div>
                      </td>
                      <td className="dim">{contact.company_name}</td>
                      <td className="dim nowrap">{titleCase(contact.person.department)}</td>
                      <td>
                        <ClassificationBadge value={contact.person.best_contact_classification} />
                        {contact.person.email ? (
                          <div className="cell-sub mono">{contact.person.email}</div>
                        ) : null}
                      </td>
                      <td className="num">
                        <Score value={contact.relevance_score} />
                      </td>
                      <td>
                        <ReviewBadge status={contact.person.review_status} />
                      </td>
                      <td>
                        <OutreachBadge status={contact.person.outreach_status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <div className="cols-even">
          <section className="card">
            <div className="card-head">
              <h2>Targeting</h2>
            </div>
            <div className="card-body">
              <dl className="kv">
                <dt>Country</dt>
                <dd>{campaign.target_country}</dd>
                <dt>Cities</dt>
                <dd>{campaign.target_cities?.join(", ") || "any"}</dd>
                <dt>Industries</dt>
                <dd>{campaign.industries?.join(", ") || "any"}</dd>
                <dt>Keywords</dt>
                <dd>{campaign.keywords?.join(", ") || "—"}</dd>
                <dt>Titles</dt>
                <dd>{campaign.target_titles?.join(" · ") || "platform defaults"}</dd>
                <dt>Job search terms</dt>
                <dd>{campaign.job_search_terms?.join(" · ") || "uses target titles"}</dd>
                <dt>Job boards</dt>
                <dd>{campaign.job_boards?.join(" · ") || "default sites"}</dd>
                <dt>Jobs per query</dt>
                <dd>{campaign.jobs_per_query}</dd>
                <dt>Max posting age</dt>
                <dd>{campaign.job_age_hours ? `${campaign.job_age_hours} hours` : "provider default"}</dd>
                <dt>Min job score</dt>
                <dd>{campaign.min_job_score ?? "—"}</dd>
                <dt>Job enrichment</dt>
                <dd>{campaign.job_enrichment_enabled ? "enabled" : "disabled"}</dd>
                <dt>Contact discovery</dt>
                <dd>{campaign.contact_discovery_enabled ? "enabled" : "disabled"}</dd>
                <dt>Status</dt>
                <dd>{campaign.status}</dd>
                <dt>Created</dt>
                <dd>
                  <Time value={campaign.created_at} />
                </dd>
              </dl>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>How selection works</h2>
            </div>
            <div className="card-body">
              <p className="subtle" style={{ fontSize: 12.5 }}>
                People are scored 0–100 across department fit (30), seniority (25), current
                employment evidence (20), UAE geography (15) and hiring signal (10). Only the top{" "}
                {campaign.contacts_per_company} per company are attached to the campaign. Selection is
                not approval: a human must still approve each person before any export.
              </p>
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
