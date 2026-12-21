import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { AnswerBankEntry, CandidateProfile } from "@/lib/types";
import { ErrorPanel, PageHeader } from "@/components/ui";
import { AnswerBankPanel } from "@/components/answer-bank";

export default async function AnswerBankPage() {
  const [profilesResult, answersResult] = await Promise.all([
    tryApi<CandidateProfile[]>("/api/candidate-profiles"),
    tryApi<AnswerBankEntry[]>("/api/answer-bank?include_inactive=false"),
  ]);
  const profiles = profilesResult.data ?? [];
  const entries = answersResult.data ?? [];

  return (
    <>
      <PageHeader
        title="Answer bank"
        description="Approved reusable answers for application forms. Sensitive values are encrypted and never returned in plaintext; autopilot only uses approved answers and blocks unknown mandatory questions."
        actions={
          <>
            <Link href="/settings" className="button secondary">
              Profile facts &amp; CVs
            </Link>
            <Link href="/approvals" className="button primary">
              Approvals
            </Link>
          </>
        }
      />
      <div className="stack">
        {profilesResult.error ? <ErrorPanel message={profilesResult.error} /> : null}
        {answersResult.error ? <ErrorPanel message={answersResult.error} /> : null}
        {profiles.length === 0 ? (
          <div className="card">
            <div className="card-body">
              <p className="faint">Create a candidate profile before adding answers.</p>
            </div>
          </div>
        ) : (
          <AnswerBankPanel profiles={profiles} entries={entries} />
        )}
      </div>
    </>
  );
}
