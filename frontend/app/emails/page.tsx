import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { Application, EmailAccount, EmailThreadEntry } from "@/lib/types";
import { ErrorPanel, PageHeader } from "@/components/ui";
import { EmailWorkspace } from "@/components/emails";

export default async function EmailsPage() {
  const [threadsResult, accountsResult, applicationsResult] = await Promise.all([
    tryApi<EmailThreadEntry[]>("/api/emails?limit=100"),
    tryApi<EmailAccount[]>("/api/email/accounts"),
    tryApi<Application[]>("/api/applications?limit=200"),
  ]);
  const applications = applicationsResult.data ?? [];
  const applicationOptions = applications.map((application) => ({
    id: application.id,
    label: `${application.job_title ?? "Untitled role"} · ${application.company_name ?? "—"} · ${application.submission_status ?? application.status}`,
  }));

  return (
    <>
      <PageHeader
        title="Email monitoring"
        description="Inbound email threads are classified deterministically, linked to applications when unambiguous, and surfaced with reply drafts. Reply drafts are fact-gated and always require explicit approval before sending; offers are never auto-accepted."
        actions={
          <>
            <Link href="/interviews" className="button secondary">
              Interviews
            </Link>
            <Link href="/settings" className="button primary">
              Settings &amp; accounts
            </Link>
          </>
        }
      />
      <div className="stack">
        {threadsResult.error ? <ErrorPanel message={threadsResult.error} /> : null}
        {accountsResult.error ? <ErrorPanel message={accountsResult.error} /> : null}
        <EmailWorkspace
          threads={threadsResult.data ?? []}
          accounts={accountsResult.data ?? []}
          applicationOptions={applicationOptions}
        />
      </div>
    </>
  );
}
