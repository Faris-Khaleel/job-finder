export default function Loading() {
  return (
    <div className="stack" aria-busy="true" aria-live="polite">
      <div className="page-loading">Loading…</div>
      <div className="card" style={{ minHeight: 140 }} />
      <div className="card" style={{ minHeight: 240 }} />
    </div>
  );
}
