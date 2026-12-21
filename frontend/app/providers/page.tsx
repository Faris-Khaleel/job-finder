import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { ProviderHealth } from "@/lib/types";
import { relativeTime, titleCase } from "@/lib/format";
import { EmptyState, ErrorPanel, PageHeader, ProviderDot, StatCard, Time } from "@/components/ui";

export default async function ProvidersPage() {
  const { data: health, error } = await tryApi<ProviderHealth>("/api/providers/health");

  if (!health) {
    return (
      <>
        <PageHeader title="Providers" />
        <ErrorPanel message={error ?? "Unknown error"} />
      </>
    );
  }

  const providers = health.providers;
  const circuitsOpen = providers.filter((provider) => provider.circuit_open).length;
  const blocked = health.boards.last_blocked_boards;
  const labels = health.boards.ats_labels ?? {};

  return (
    <>
      <PageHeader
        title="Provider health"
        description="Live health, failure streaks and circuit breakers for discovery providers. A failing provider is skipped until its cooldown ends; blocked boards are reported honestly."
        actions={
          <>
            <Link href="/schedules" className="button secondary">
              Schedules
            </Link>
            <Link href="/settings" className="button primary">
              Policy &amp; kill switch
            </Link>
          </>
        }
      />

      <div className="stack">
        {health.halted ? (
          <div className="alert">
            <strong>Automation is halted by the global emergency stop.</strong> Scheduled discovery
            and watchlist runs are paused until resumed in Settings.
          </div>
        ) : null}

        <div className="grid-stats">
          <StatCard label="Providers tracked" value={providers.length} foot={`generated ${relativeTime(health.generated_at)}`} accent />
          <StatCard
            label="Circuits open"
            value={circuitsOpen}
            foot="3 consecutive failures open a 15m circuit"
          />
          <StatCard
            label="JobSpy boards"
            value={health.boards.jobspy_sites_configured.length}
            foot={`${health.boards.jobspy_sites_supported.length} supported · robots-gated`}
          />
          <StatCard
            label="Spend last 24h"
            value={`$${health.spend.total_window_usd.toFixed(2)}`}
            foot={`all time $${health.spend.total_all_time_usd.toFixed(2)}`}
          />
        </div>

        <section className="card">
          <div className="card-head">
            <h2>Providers</h2>
            <span className="mono faint">{providers.length}</span>
          </div>
          {providers.length === 0 ? (
            <div className="card-body">
              <EmptyState title="No providers configured" />
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Provider</th>
                    <th>Status</th>
                    <th>Circuit</th>
                    <th>Failures</th>
                    <th>Last success</th>
                    <th>Last error</th>
                    <th className="num">24h req</th>
                    <th className="num">24h cost</th>
                  </tr>
                </thead>
                <tbody>
                  {providers.map((provider) => {
                    const state = provider.state;
                    return (
                      <tr key={provider.name}>
                        <td>
                          <div className="cell-main">
                            <ProviderDot healthy={provider.healthy} enabled={provider.enabled} />
                            <div>
                              <div className="cell-title">{titleCase(provider.name)}</div>
                              <div className="cell-sub">
                                {provider.capabilities.length > 0
                                  ? provider.capabilities.join(" · ")
                                  : "job discovery"}
                                {provider.paid ? " · paid" : " · free / local"}
                              </div>
                            </div>
                          </div>
                        </td>
                        <td>
                          <span
                            className={`badge ${
                              !provider.enabled
                                ? "neutral"
                                : provider.healthy
                                  ? "ok"
                                  : "bad"
                            }`}
                          >
                            {!provider.enabled ? "disabled" : provider.healthy ? "healthy" : state?.status ?? "unhealthy"}
                          </span>
                          {provider.detail ? (
                            <div className="cell-sub" style={{ maxWidth: 220, overflowWrap: "anywhere" }}>
                              {provider.detail}
                            </div>
                          ) : null}
                        </td>
                        <td>
                          <span className={`badge ${provider.circuit_open ? "bad" : "ok"}`}>
                            {provider.circuit_open ? "open" : "closed"}
                          </span>
                          {state?.circuit_open_until ? (
                            <div className="cell-sub">
                              until <Time value={state.circuit_open_until} />
                            </div>
                          ) : null}
                        </td>
                        <td className="num">{state?.consecutive_failures ?? 0}</td>
                        <td className="dim nowrap">
                          {state?.last_success_at ? <Time value={state.last_success_at} /> : "—"}
                        </td>
                        <td className="dim" style={{ maxWidth: 260, overflowWrap: "anywhere" }}>
                          {state?.last_error ? (
                            <>
                              {state.last_error}
                              <div className="cell-sub">
                                {state.last_error_at ? <Time value={state.last_error_at} /> : null}
                              </div>
                            </>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="num dim">{provider.requests_24h}</td>
                        <td className="num dim">${provider.cost_24h_usd.toFixed(2)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <div className="cols">
          <section className="card">
            <div className="card-head">
              <h2>Boards &amp; ATS coverage</h2>
              <span className="mono faint">robots gate {health.boards.robots_gated ? "on" : "off"}</span>
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              <div>
                <h3 style={{ marginBottom: 8 }}>JobSpy sites</h3>
                <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                  {health.boards.jobspy_sites_supported.map((site) => (
                    <span
                      key={site}
                      className={`chip${health.boards.jobspy_sites_configured.includes(site) ? "" : " faint"}`}
                    >
                      {site}
                      {health.boards.jobspy_sites_configured.includes(site) ? " · configured" : " · not set"}
                    </span>
                  ))}
                </div>
                <p className="faint" style={{ fontSize: 11.5, margin: "8px 0 0" }}>
                  LinkedIn and Indeed are excluded from automated scraping. Bayt is polled at a slower
                  cadence and reports blocked boards honestly.
                </p>
              </div>

              <div>
                <h3 style={{ marginBottom: 8 }}>Last blocked boards</h3>
                {blocked.length === 0 ? (
                  <p className="faint">No blocked boards recorded in recent scheduled discovery tasks.</p>
                ) : (
                  <div className="row" style={{ gap: 6 }}>
                    {blocked.map((board) => (
                      <span className="badge bad" key={board}>
                        {board}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <h3 style={{ marginBottom: 8 }}>Supported ATS adapters</h3>
                <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                  {health.boards.supported_ats.map((ats) => (
                    <span className="chip" key={ats}>
                      {labels[ats] ?? ats}
                    </span>
                  ))}
                </div>
              </div>

              <div>
                <h3 style={{ marginBottom: 8 }}>Manual intake only (detected, not auto-polled)</h3>
                <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                  {health.boards.manual_intake_only.map((ats) => (
                    <span className="chip" key={ats}>
                      {labels[ats] ?? ats}
                    </span>
                  ))}
                </div>
                <p className="faint" style={{ fontSize: 11.5, margin: "8px 0 0" }}>
                  Workday and Oracle tenants are detected on intake and handled through{" "}
                  <Link href="/jobs" className="link">
                    Add job URL
                  </Link>{" "}
                  on the Jobs page.
                </p>
              </div>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>Spend</h2>
              <span className="mono faint">last {health.spend.window_hours}h</span>
            </div>
            {health.spend.by_provider.length === 0 ? (
              <div className="card-body">
                <EmptyState title="No provider calls recorded">
                  Local / free providers are the baseline; paid providers stay disabled by default.
                </EmptyState>
              </div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Provider</th>
                      <th className="num">Calls</th>
                      <th className="num">Requests</th>
                      <th className="num">Failures</th>
                      <th className="num">Cost USD</th>
                    </tr>
                  </thead>
                  <tbody>
                    {health.spend.by_provider.map((row) => (
                      <tr key={row.provider}>
                        <td className="mono">{row.provider}</td>
                        <td className="num">{row.calls}</td>
                        <td className="num">{row.requests}</td>
                        <td className="num">{row.failures}</td>
                        <td className="num">${row.cost_usd.toFixed(4)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="card-body">
              <dl className="kv">
                <dt>Window total</dt>
                <dd className="mono">${health.spend.total_window_usd.toFixed(4)}</dd>
                <dt>All-time total</dt>
                <dd className="mono">${health.spend.total_all_time_usd.toFixed(4)}</dd>
              </dl>
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
