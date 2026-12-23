const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

/** The error for a failed call. The server puts its reason in `detail`
 *  ("side must be buy or sell", "insufficient buying power"); when it gives
 *  one, the message leads with it so a page can show it. */
export async function apiError(res: Response): Promise<Error> {
  let detail = "";
  try {
    const body: unknown = await res.json();
    const d = (body as { detail?: unknown } | null)?.detail;
    if (typeof d === "string") detail = d.trim();
  } catch {
    // no JSON body
  }
  return new Error(detail ? `${detail} (API error: ${res.status})` : `API error: ${res.status}`);
}

export async function apiFetch<T>(
  path: string,
  params?: Record<string, string | number | undefined>
): Promise<T> {
  const url = new URL(path, API_BASE);
  if (params) {
    Object.entries(params).forEach(([key, val]) => {
      if (val !== undefined && val !== null) {
        url.searchParams.set(key, String(val));
      }
    });
  }
  const res = await fetch(url.toString());
  if (!res.ok) throw await apiError(res);
  return res.json();
}

export async function apiPost<T>(
  path: string,
  params?: Record<string, string | number | undefined>
): Promise<T> {
  const url = new URL(path, API_BASE);
  if (params) {
    Object.entries(params).forEach(([key, val]) => {
      if (val !== undefined && val !== null) {
        url.searchParams.set(key, String(val));
      }
    });
  }
  const res = await fetch(url.toString(), { method: "POST" });
  if (!res.ok) throw await apiError(res);
  return res.json();
}

export async function apiPostJson<T>(
  path: string,
  body: Record<string, unknown>,
  headers?: Record<string, string>
): Promise<T> {
  const url = new URL(path, API_BASE);
  const res = await fetch(url.toString(), {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw await apiError(res);
  return res.json();
}

export async function apiDelete<T>(path: string): Promise<T> {
  const url = new URL(path, API_BASE);
  const res = await fetch(url.toString(), { method: "DELETE" });
  if (!res.ok) throw await apiError(res);
  return res.json();
}
