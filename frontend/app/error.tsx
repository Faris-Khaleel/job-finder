"use client";

import { useEffect } from "react";

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="card">
      <div className="card-head">
        <h2>Something went wrong</h2>
      </div>
      <div className="card-body stack">
        <p className="subtle" style={{ margin: 0 }}>
          This page could not be rendered. The API or its data may be unavailable.
        </p>
        <div>
          <button className="button primary small" type="button" onClick={reset}>
            Try again
          </button>
        </div>
      </div>
    </div>
  );
}
