import Link from "next/link";
import { tryApi } from "@/lib/api";
import type {
  ApiKeyMetadata,
  AutomationPolicy,
  CandidateProfile,
  ProviderStatus,
  SecretMetadata,
  Settings,
  Suppression,
} from "@/lib/types";
import { EmptyState, ErrorPanel, PageHeader, ProviderDot, Time } from "@/components/ui";
import { SettingsForm, SuppressionManager } from "@/components/forms";
import {
  AutomationPolicyPanel,
  ProfileFactsForm,
  RescoreButton,
} from "@/components/settings-poc";
import { CredentialsPanel, CvApprovalPanel } from "@/components/autopilot-settings";

function Flag({ on }: { on: boolean }) {
  return <span className={`badge ${on ? "ok" : "neutral"}`}>{on ? "on" : "off"}</span>;
}

export default async function SettingsPage() {
  const [
    settingsResult,
    providersResult,
    suppressionsResult,
    profilesResult,
    policyResult,
    secretsResult,
    apiKeysResult,
  ] = await Promise.all([
    tryApi<Settings>("/api/settings"),
    tryApi<ProviderStatus[]>("/api/providers"),
    tryApi<Suppression[]>("/api/suppressions"),
    tryApi<CandidateProfile[]>("/api/candidate-profiles"),
    tryApi<AutomationPolicy>("/api/automation-policy"),
    tryApi<SecretMetadata[]>("/api/secrets"),
    tryApi<ApiKeyMetadata[]>("/api/api-keys"),
  ]);

  const settings = settingsResult.data;
  const providers = providersResult.data ?? [];
  const profiles = profilesResult.data ?? [];
  const policy = policyResult.data;

  return (
    <>
      <PageHeader
        title="Settings"
        description="Scoring weights, verification policy and provider switches. Paid providers stay disabled unless a key is configured and their flag is turned on."
      />

      <div className="stack">
        {settingsResult.error ? <ErrorPanel message={settingsResult.error} /> : null}

        {settings ? (
          <div className="cols">
            <section className="card">
              <div className="card-head">
                <h2>Relevance scoring</h2>
                <span className="mono faint">0–100</span>
              </div>
              <div className="card-body">
                <SettingsForm settings={settings} />
              </div>
            </section>

            <div className="stack">
              <section className="card">
                <div className="card-head">
                  <h2>Verification policy</h2>
                </div>
                <div className="card-body">
                  <dl className="kv">
                    <dt>Min publish confidence</dt>
                    <dd>{settings.min_publish_confidence.toFixed(2)}</dd>
                    <dt>Contacts per company</dt>
                    <dd>{settings.default_contacts_per_company}</dd>
                    <dt>Min relevance score</dt>
                    <dd>{settings.min_relevance_score}</dd>
                    <dt>Retention</dt>
                    <dd>{settings.retention_days} days</dd>
                    <dt>SMTP probe</dt>
                    <dd>
                      <Flag on={settings.smtp_probe_enabled} />{" "}
                      <span className="faint">mailbox check, port 25</span>
                    </dd>
                    <dt>Pattern inference</dt>
                    <dd>
                      <Flag on={settings.email_pattern_inference_enabled} />{" "}
                      <span className="faint">kept internal until verified</span>
                    </dd>
                    <dt>robots.txt</dt>
                    <dd>
                      <Flag on={settings.respect_robots_txt} />{" "}
                      <span className="faint">disallowed paths are skipped</span>
                    </dd>
                  </dl>
                  <div className="notice" style={{ marginTop: 14 }}>
                    Domain-validated means the MX record accepts mail. It never means the mailbox
                    belongs to the person. Only SMTP or a paid provider can raise a contact above
                    that level.
                  </div>
                </div>
              </section>

              <section className="card">
                <div className="card-head">
                  <h2>Environment</h2>
                </div>
                <div className="card-body">
                  <dl className="kv">
                    <dt>Application</dt>
                    <dd>{settings.app_name}</dd>
                    <dt>Mode</dt>
                    <dd>{settings.environment}</dd>
                    <dt>Downstream</dt>
                    <dd>approved records only · no sending</dd>
                  </dl>
                </div>
              </section>
            </div>
          </div>
        ) : null}

        {profilesResult.error ? <ErrorPanel message={profilesResult.error} /> : null}

        <section className="card">
          <div className="card-head">
            <h2>Candidate profile &amp; eligibility facts</h2>
            <span className="mono faint">
              {profiles.length} profile{profiles.length === 1 ? "" : "s"} · operator supplied
            </span>
          </div>
          <div className="card-body">
            {profiles.length === 0 ? (
              <EmptyState title="No candidate profile">
                Create a candidate profile through the API or seed data before scoring jobs.
              </EmptyState>
            ) : (
              <div className="stack" style={{ gap: 18 }}>
                {profiles.map((profile, index) => (
                  <details key={profile.id} open={index === 0}>
                    <summary
                      style={{
                        cursor: "pointer",
                        fontWeight: 550,
                        marginBottom: 12,
                      }}
                    >
                      {profile.name}
                      <span className="faint mono" style={{ marginLeft: 8, fontSize: 11 }}>
                        {profile.current_title ?? "no title"} · mode {profile.application_mode} ·{" "}
                        {profile.cvs.length} CV{profile.cvs.length === 1 ? "" : "s"}
                      </span>
                    </summary>
                    <div className="stack" style={{ gap: 12 }}>
                      <ProfileFactsForm profile={profile} />
                      <div>
                        <h3 style={{ marginBottom: 8 }}>CV variants &amp; autopilot approval</h3>
                        <CvApprovalPanel profile={profile} />
                      </div>
                      <RescoreButton profileId={profile.id} />
                    </div>
                  </details>
                ))}
              </div>
            )}
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Secrets &amp; scoped API keys</h2>
            <span className="mono faint">write-only secrets · scoped keys</span>
          </div>
          <div className="card-body">
            {secretsResult.error || apiKeysResult.error ? (
              <div className="alert" style={{ marginBottom: 12 }}>
                {secretsResult.error ?? apiKeysResult.error}
              </div>
            ) : null}
            <CredentialsPanel
              secrets={secretsResult.data ?? []}
              apiKeys={apiKeysResult.data ?? []}
            />
          </div>
        </section>

        {policyResult.error ? <ErrorPanel message={policyResult.error} /> : null}
        <section className="card">
          <div className="card-head">
            <h2>Automation policy &amp; kill switch</h2>
            <span className="mono faint">
              {policy ? (
                <>
                  updated <Time value={policy.updated_at} />
                </>
              ) : (
                "policy unavailable"
              )}
            </span>
          </div>
          <div className="card-body">
            {policy ? (
              <AutomationPolicyPanel policy={policy} />
            ) : (
              <ErrorPanel message={policyResult.error ?? "Policy not loaded"} />
            )}
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Providers</h2>
            <span className="row" style={{ gap: 10 }}>
              <span className="mono faint">{providers.length}</span>
              <Link href="/providers" className="button ghost small">
                Health, circuits &amp; spend →
              </Link>
            </span>
          </div>
          {providersResult.error ? (
            <div className="card-body">
              <ErrorPanel message={providersResult.error} />
            </div>
          ) : providers.length === 0 ? (
            <div className="card-body">
              <EmptyState title="No providers configured" />
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Provider</th>
                    <th>Capabilities</th>
                    <th>Status</th>
                    <th>Cost model</th>
                    <th className="num">Latency</th>
                    <th className="num">24h requests</th>
                    <th className="num">24h cost</th>
                    <th>Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {providers.map((provider) => (
                    <tr key={provider.name}>
                      <td>
                        <div className="cell-main">
                          <ProviderDot healthy={provider.healthy} enabled={provider.enabled} />
                          <span className="cell-title">{provider.name.replace(/_/g, " ")}</span>
                        </div>
                      </td>
                      <td>
                        <div className="row" style={{ gap: 4 }}>
                          {provider.capabilities.map((capability) => (
                            <span className="chip" key={capability}>
                              {capability}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            !provider.enabled ? "neutral" : provider.healthy ? "ok" : "bad"
                          }`}
                        >
                          {!provider.enabled ? "disabled" : provider.healthy ? "healthy" : "unhealthy"}
                        </span>
                      </td>
                      <td className="dim">{provider.paid ? "paid" : "free / local"}</td>
                      <td className="num dim">
                        {provider.latency_ms != null ? `${provider.latency_ms} ms` : "—"}
                      </td>
                      <td className="num dim">{provider.requests_24h}</td>
                      <td className="num dim">
                        {provider.paid ? `$${provider.cost_24h_usd.toFixed(2)}` : "$0.00"}
                      </td>
                      <td className="dim" style={{ maxWidth: 260, overflowWrap: "anywhere" }}>
                        {provider.detail || "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Suppression list</h2>
            <span className="mono faint">{suppressionsResult.data?.length ?? 0}</span>
          </div>
          <div className="card-body">
            {suppressionsResult.error ? (
              <ErrorPanel message={suppressionsResult.error} />
            ) : (
              <SuppressionManager entries={suppressionsResult.data ?? []} />
            )}
          </div>
        </section>

        <div className="notice">
          Provider credentials are read from environment variables only. A paid provider is never
          called while its <span className="mono">*_ENABLED</span> flag is false, regardless of
          database content.
        </div>
      </div>
    </>
  );
}
