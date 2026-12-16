import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { Campaign } from "@/lib/types";
import { formatDateTime } from "@/lib/format";
import { EmptyState, ErrorPanel, PageHeader, Time } from "@/components/ui";
import { CampaignForm } from "@/components/forms";

export default async function CampaignsPage() {
  const { data, error } = await tryApi<Campaign[]>("/api/campaigns");

  return (
    <>
      <PageHeader
        eyebrow="Discovery"
        title="Campaigns"
        description="A campaign defines who to look for and how many contacts each company should yield. Running one only reads public sources."
      />

      <div className="stack">
        {error ? <ErrorPanel message={error} /> : null}

        <section className="card">
          <div className="card-head">
            <h2>Active campaigns</h2>
            <span className="mono faint">{data?.length ?? 0}</span>
          </div>
          {data && data.length === 0 ? (
            <div className="card-body">
              <EmptyState title="No campaign yet">
                Create one below, then seed companies with <span className="mono">leadforge seed</span>.
              </EmptyState>
            </div>
          ) : data ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Campaign</th>
                    <th>Target</th>
                    <th>Titles</th>
                    <th>Job boards</th>
                    <th className="num">Per query</th>
                    <th className="num">Per co.</th>
                    <th className="num">Max co.</th>
                    <th className="num">Min conf.</th>
                    <th>Status</th>
                    <th>Last run</th>
                  </tr>
                </thead>
                <tbody>
                  {data.map((campaign) => (
                    <tr key={campaign.id}>
                      <td>
                        <Link href={`/campaigns/${campaign.id}`} className="link cell-title">
                          {campaign.name}
                        </Link>
                        <div className="cell-sub">{campaign.description ?? "—"}</div>
                      </td>
                      <td className="dim">
                        {campaign.target_country}
                        {campaign.target_cities?.length ? (
                          <div className="cell-sub">{campaign.target_cities.join(", ")}</div>
                        ) : null}
                      </td>
                      <td className="dim">
                        {(campaign.target_titles ?? []).slice(0, 3).join(", ") || "default"}
                        {(campaign.target_titles?.length ?? 0) > 3 ? "…" : ""}
                      </td>
                      <td className="dim">
                        {(campaign.job_boards ?? []).join(", ") || "default sites"}
                        <div className="cell-sub">
                          {campaign.job_search_terms?.length
                            ? campaign.job_search_terms.slice(0, 2).join(", ")
                            : "uses target titles"}
                        </div>
                      </td>
                      <td className="num">{campaign.jobs_per_query}</td>
                      <td className="num">{campaign.contacts_per_company}</td>
                      <td className="num">{campaign.max_companies}</td>
                      <td className="num dim">{campaign.min_confidence.toFixed(2)}</td>
                      <td>
                        <span className={`badge ${campaign.status === "active" ? "ok" : "neutral"}`}>
                          {campaign.status}
                        </span>
                      </td>
                      <td className="dim nowrap">
                        <Time value={campaign.last_run_at} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>

        <section className="card">
          <div className="card-head">
            <h2>New campaign</h2>
            <span className="mono faint">nothing is sent</span>
          </div>
          <div className="card-body">
            <CampaignForm />
            {data?.[0]?.last_run_at ? (
              <p className="faint" style={{ fontSize: 11, marginTop: 14 }}>
                Last campaign activity {formatDateTime(data[0].last_run_at)}
              </p>
            ) : null}
          </div>
        </section>
      </div>
    </>
  );
}
