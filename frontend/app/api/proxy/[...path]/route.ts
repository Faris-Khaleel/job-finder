import { NextRequest, NextResponse } from "next/server";

const API_URL = (
  process.env.LEADFORGE_API_URL ?? "http://127.0.0.1:8000"
).replace(/\/$/, "");
const API_KEY = process.env.ADMIN_API_KEY ?? process.env.LEADFORGE_API_KEY ?? "";

async function proxy(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  const { path } = await context.params;
  const search = request.nextUrl.search ?? "";
  const target = `${API_URL}/api/${path.join("/")}${search}`;

  const headers: Record<string, string> = { Accept: "application/json" };
  const contentType = request.headers.get("content-type");
  if (contentType) headers["Content-Type"] = contentType;
  if (API_KEY) headers["X-API-Key"] = API_KEY;

  let body: string | undefined;
  if (!["GET", "HEAD"].includes(request.method)) {
    body = await request.text();
  }

  const upstream = await fetch(target, {
    method: request.method,
    headers,
    body: body || undefined,
    cache: "no-store",
    redirect: "manual",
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
}

export const GET = proxy;
export const POST = proxy;
export const PATCH = proxy;
export const PUT = proxy;
export const DELETE = proxy;
