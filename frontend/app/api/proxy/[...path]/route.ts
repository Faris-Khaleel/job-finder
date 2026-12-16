import { NextRequest, NextResponse } from "next/server";

const API_URL = (
  process.env.LEADFORGE_API_URL ?? "http://127.0.0.1:8000"
).replace(/\/$/, "");
const API_KEY = process.env.ADMIN_API_KEY ?? process.env.LEADFORGE_API_KEY ?? "";
const TIMEOUT_MS = 30_000;

function jsonError(detail: string, status: number) {
  return NextResponse.json({ detail }, { status });
}

function sameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host") ?? request.nextUrl.host;
  if (origin) {
    try {
      const parsed = new URL(origin);
      return parsed.host === host;
    } catch {
      return false;
    }
  }
  const fetchSite = request.headers.get("sec-fetch-site");
  return !fetchSite || fetchSite === "same-origin" || fetchSite === "none";
}

async function proxy(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  const { path } = await context.params;
  if (
    !path.length ||
    path.some(
      (segment) =>
        !segment ||
        segment === "." ||
        segment === ".." ||
        segment.includes("/") ||
        segment.includes("\\") ||
        segment.includes("%2e") ||
        segment.includes("%2f"),
    )
  ) {
    return jsonError("invalid proxy path", 400);
  }

  const mutating = !["GET", "HEAD"].includes(request.method);
  if (mutating && !sameOrigin(request)) {
    return jsonError("cross-origin request rejected", 403);
  }

  const search = request.nextUrl.search ?? "";
  const target = `${API_URL}/api/${path.join("/")}${search}`;

  const headers: Record<string, string> = { Accept: "application/json" };
  const contentType = request.headers.get("content-type");
  if (contentType) headers["Content-Type"] = contentType;
  if (API_KEY) headers["X-API-Key"] = API_KEY;

  let body: string | undefined;
  if (mutating) {
    body = await request.text();
  }

  try {
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body: body || undefined,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });

    const responseHeaders = new Headers();
    const upstreamType = upstream.headers.get("content-type");
    if (upstreamType) responseHeaders.set("content-type", upstreamType);
    const disposition = upstream.headers.get("content-disposition");
    if (disposition) responseHeaders.set("content-disposition", disposition);

    const payload = await upstream.arrayBuffer();
    return new NextResponse(payload, {
      status: upstream.status,
      headers: responseHeaders,
    });
  } catch (error) {
    const timeout = error instanceof Error && error.name === "TimeoutError";
    return jsonError(
      timeout ? "API request timed out" : "Cannot reach the LeadForge API",
      504,
    );
  }
}

export const GET = proxy;
export const POST = proxy;
export const PATCH = proxy;
export const PUT = proxy;
export const DELETE = proxy;
