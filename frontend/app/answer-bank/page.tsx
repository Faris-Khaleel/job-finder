import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { ApplicationProfile, CandidateProfile } from "@/lib/types";
import { ErrorPanel, PageHeader } from "@/components/ui";
import { ApplicationProfilePanel } from "@/components/application-profile";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value[0] ?? "";
  return value ?? "";
}

export default async function AnswerBankPage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  const requestedProfile = one(params.profile);
  const profilesResult = await tryApi<CandidateProfile[]>("/api/candidate-profiles");
  const profiles = profilesResult.data ?? [];
  const activeProfile =
    profiles.find((profile) => profile.id === requestedProfile) ?? profiles[0];
  const profileResult = activeProfile
    ? await tryApi<ApplicationProfile>(`/api/application-profile?profile_id=${activeProfile.id}`)
    : { data: null, error: null, status: null };
  const profile = profileResult.data;

  return (
    <>
      <PageHeader
        title="My details & common questions"
        description="Fill the details and questions application forms ask most often. Saved answers are approved for the agent to reuse; sensitive values are encrypted and masked, and nothing is invented for you."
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
        {profileResult.error ? <ErrorPanel message={profileResult.error} /> : null}
        {profiles.length === 0 ? (
          <div className="card">
            <div className="card-body">
              <p className="faint">Create a candidate profile before adding answers.</p>
            </div>
          </div>
        ) : profile && activeProfile ? (
          <ApplicationProfilePanel
            profiles={profiles}
            initialProfile={profile}
            activeProfileId={activeProfile.id}
          />
        ) : null}
      </div>
    </>
  );
}
