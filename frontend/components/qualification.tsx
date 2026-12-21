import type { EligibilityRule, QualificationComponent, QualificationExplanation } from "@/lib/types";
import { titleCase } from "@/lib/format";

export function EligibilityBadge({ status }: { status: string | null | undefined }) {
  const value = status ?? "unknown";
  const tone =
    value === "eligible" ? "ok" : value === "needs_review" ? "warn" : value === "ineligible" ? "bad" : "neutral";
  return <span className={`badge ${tone}`}>eligibility: {value.replace(/_/g, " ")}</span>;
}

export function ApprovalStatusBadge({ status }: { status: string | null | undefined }) {
  const value = status ?? "qualified";
  const tone =
    value === "approved"
      ? "ok"
      : value === "awaiting_approval"
        ? "info"
        : value === "needs_info"
          ? "warn"
          : value === "rejected"
            ? "bad"
            : "neutral";
  return <span className={`badge ${tone}`}>{value.replace(/_/g, " ")}</span>;
}

export function RuleStatusBadge({ status }: { status: string }) {
  const tone = status === "pass" ? "ok" : status === "fail" ? "bad" : status === "needs_review" ? "warn" : "neutral";
  return <span className={`badge ${tone}`}>{status.replace(/_/g, " ")}</span>;
}

export function EligibilityRules({ rules }: { rules: EligibilityRule[] }) {
  if (!rules || rules.length === 0) return <p className="faint">No eligibility rules recorded.</p>;
  return (
    <div className="evidence">
      {rules.map((rule) => (
        <div className="evidence-item" key={rule.rule} style={{ gridTemplateColumns: "minmax(0,1fr) 120px" }}>
          <div>
            <div className="cell-title">{titleCase(rule.rule)}</div>
            <div className="cell-sub" style={{ marginTop: 4 }}>
              <strong>Posting evidence:</strong> {rule.evidence || "—"}
            </div>
            <div className="cell-sub" style={{ marginTop: 2 }}>
              <strong>Profile fact:</strong> {rule.profile_fact || "—"}
            </div>
          </div>
          <div style={{ textAlign: "right" }}>
            <RuleStatusBadge status={rule.status} />
          </div>
        </div>
      ))}
    </div>
  );
}

const COMPONENT_ORDER = ["skills", "experience", "seniority", "role_relevance", "location", "compensation"];

export function ComponentBreakdown({
  components,
}: {
  components: Record<string, QualificationComponent> | null | undefined;
}) {
  if (!components) return <p className="faint">No weighted components recorded.</p>;
  const names = [
    ...COMPONENT_ORDER.filter((name) => name in components),
    ...Object.keys(components).filter((name) => !COMPONENT_ORDER.includes(name)),
  ];
  return (
    <div className="stack" style={{ gap: 10 }}>
      {names.map((name) => {
        const part = components[name];
        const scorePct = part.applicable && part.score != null ? Math.round(part.score * 100) : null;
        return (
          <div key={name}>
            <div className="meter-row" style={{ gridTemplateColumns: "120px minmax(0,1fr) 120px" }}>
              <span className="label">{name.replace(/_/g, " ")}</span>
              <span title={part.detail ?? undefined}>
                <span className="progress" style={{ display: "block" }}>
                  <span
                    style={{
                      width: scorePct != null ? `${Math.max(0, Math.min(100, scorePct))}%` : "0%",
                      background: scorePct != null ? "var(--accent)" : "var(--line-strong)",
                    }}
                  />
                </span>
              </span>
              <span className="value" style={{ textAlign: "right" }}>
                {scorePct != null
                  ? `${scorePct}% · w${part.weight}${part.contribution != null ? ` · ${part.contribution.toFixed(1)}` : ""}`
                  : "not applicable"}
              </span>
            </div>
            {part.detail ? (
              <div className="cell-sub" style={{ marginLeft: 132, marginTop: 3 }}>
                {part.detail}
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

export function ExplanationPanel({
  score,
  threshold,
  passedThreshold,
  scoringVersion,
  eligibilityStatus,
  rules,
  explanation,
  skipReason,
  hardBlockers,
  recommendedCv,
}: {
  score: number | null | undefined;
  threshold: number | null | undefined;
  passedThreshold: boolean | null | undefined;
  scoringVersion: string | null | undefined;
  eligibilityStatus: string | null | undefined;
  rules: EligibilityRule[];
  explanation: QualificationExplanation | null | undefined;
  skipReason: string | null | undefined;
  hardBlockers: string[];
  recommendedCv: { name: string; version?: string | null } | null | undefined;
}) {
  const descriptionQuality = explanation?.description_quality;
  const legacyScore = explanation?.legacy_score;
  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <EligibilityBadge status={eligibilityStatus} />
        <span className={`badge ${passedThreshold ? "ok" : "neutral"}`}>
          {passedThreshold ? "passed threshold" : "below threshold"}
        </span>
        <span className="chip mono">
          {score != null ? score.toFixed(1) : "—"} / threshold {threshold != null ? threshold.toFixed(0) : "—"}
        </span>
        <span className="chip mono">{scoringVersion ?? "unversioned"}</span>
        {descriptionQuality?.insufficient ? (
          <span className="badge warn">
            thin description · {descriptionQuality.chars ?? 0} chars
          </span>
        ) : null}
        {legacyScore != null ? <span className="chip mono">legacy {legacyScore.toFixed(1)}</span> : null}
        {explanation?.llm ? <span className="badge info">LLM nudge recorded</span> : null}
      </div>

      {explanation?.llm ? (
        <div className="notice">
          LLM adjustment is clamped and recorded for transparency. It cannot change eligibility rules
          or override the eligibility gate.
        </div>
      ) : null}

      {skipReason || hardBlockers.length > 0 ? (
        <div className="alert">
          {hardBlockers.length > 0 ? (
            <div>
              <strong>Hard blockers:</strong> {hardBlockers.join("; ")}
            </div>
          ) : null}
          {skipReason ? (
            <div style={{ marginTop: hardBlockers.length > 0 ? 6 : 0 }}>
              <strong>Skip reason:</strong> {skipReason}
            </div>
          ) : null}
        </div>
      ) : null}

      <div>
        <h3 style={{ marginBottom: 8 }}>Eligibility gate</h3>
        <EligibilityRules rules={rules} />
      </div>

      <div>
        <h3 style={{ marginBottom: 10 }}>Weighted score components</h3>
        <ComponentBreakdown components={explanation?.components} />
        <p className="faint" style={{ fontSize: 11.5, margin: "10px 0 0" }}>
          Weights: skills 30, experience 25, seniority 15, role relevance 15, location 10,
          compensation 5. Missing data is renormalised, never invented.
        </p>
      </div>

      {recommendedCv ? (
        <div className="notice">
          <strong>Recommended CV:</strong> {recommendedCv.name}
          {recommendedCv.version ? ` · ${recommendedCv.version}` : ""}
        </div>
      ) : null}
    </div>
  );
}
