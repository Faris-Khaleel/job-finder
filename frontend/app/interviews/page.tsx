import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { Application, InterviewEntry } from "@/lib/types";
import { ErrorPanel, PageHeader } from "@/components/ui";
import { InterviewWorkspace } from "@/components/interviews";

export default async function InterviewsPage() {
  const [interviewsResult, applicationsResult] = await Promise.all([
    tryApi<InterviewEntry[]>("/api/interviews"),
    tryApi<Application[]>("/api/applications?limit=200"),
  ]);
  const applicationOptions = (applicationsResult.data ?? []).map((application) => ({
    id: application.id,
    label: `${application.job_title ?? "Untitled role"} · ${application.company_name ?? "—"} · ${application.status}`,
  }));

  return (
    <>
      <PageHeader
        title="Interviews"
        description="Confirmed interviews and suggested interview invitations from email. Suggestions are never auto-accepted; confirm them explicitly. Times are shown in Asia/Dubai and ICS export uses UTC."
        actions={
          <>
            <Link href="/emails" className="button secondary">
              Email threads
            </Link>
            <Link href="/applications" className="button primary">
              Applications
            </Link>
          </>
        }
      />
      <div className="stack">
        {interviewsResult.error ? <ErrorPanel message={interviewsResult.error} /> : null}
        {applicationsResult.error ? <ErrorPanel message={applicationsResult.error} /> : null}
        <InterviewWorkspace
          interviews={interviewsResult.data ?? []}
          applicationOptions={applicationOptions}
        />
      </div>
    </>
  );
}
