const API_URL = (
  process.env.LEADFORGE_API_URL ?? "http://127.0.0.1:8000"
).replace(/\/$/, "");

const API_KEY = process.env.ADMIN_API_KEY ?? process.env.LEADFORGE_API_KEY ?? "";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export function apiHeaders(): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (API_KEY) headers["X-API-Key"] = API_KEY;
  return headers;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { ...apiHeaders(), ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(detail, response.status);
  }
  return (await response.json()) as T;
}

export async function tryApi<T>(
  path: string,
): Promise<{ data: T | null; error: string | null; status: number | null }> {
  try {
    return { data: await api<T>(path), error: null, status: 200 };
  } catch (error) {
    return {
      data: null,
      error:
        error instanceof ApiError
          ? error.message
          : `Cannot reach the API at ${API_URL}. Is it running?`,
      status: error instanceof ApiError ? error.status : null,
    };
  }
}
