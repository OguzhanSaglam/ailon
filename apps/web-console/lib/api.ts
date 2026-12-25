import useSWR, { mutate, type SWRConfiguration } from "swr";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: Record<string, any> = {}) { super(message); }
}

/** Seçili arayüz dili; sunucu mesajları da bu dilde gelir. */
const uiLang = () => (typeof document !== "undefined" && document.documentElement.lang === "en" ? "en" : "tr");

export async function api<T = any>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const form = body instanceof FormData;
  const r = await fetch(`/api/v1${path}`, {
    method, credentials: "same-origin",
    headers: { "X-AILON-Client": "console", "Accept-Language": uiLang(), ...(body !== undefined && !form ? { "Content-Type": "application/json" } : {}), ...headers },
    body: body === undefined ? undefined : form ? (body as FormData) : JSON.stringify(body),
  });
  if (r.status === 204) return undefined as T;
  const data = await r.json().catch(() => null);
  if (!r.ok || data?.error) {
    if (r.status === 401 && !path.startsWith("/auth/") && typeof window !== "undefined") window.location.href = "/login";
    throw new ApiError(r.status, data?.error?.code ?? "NETWORK", data?.error?.message ?? (uiLang() === "tr" ? "Sunucuya ulaşılamadı. Bağlantıyı kontrol edip yeniden deneyin." : "The server could not be reached. Check your connection and try again."), data?.error?.details);
  }
  return data as T;
}

export const get = <T = any>(path: string) => api<T>("GET", path);
export const useApi = <T = any>(path: string | null, opts?: SWRConfiguration) =>
  useSWR<T, ApiError>(path, get, { revalidateOnFocus: false, keepPreviousData: true, shouldRetryOnError: false, ...opts });
/** Verilen önekle başlayan bütün listeleri tazeler. */
export const refresh = (...prefixes: string[]) => mutate((k) => typeof k === "string" && prefixes.some((p) => k.startsWith(p)), undefined, { revalidate: true });

export const qs = (o: Record<string, unknown>) => {
  const s = new URLSearchParams(Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => [k, String(v)])).toString();
  return s ? `?${s}` : "";
};

export type RunEvent = { event: string; data: any };
/** SSE akışını fetch ile okur; bağlantı koparsa Last-Event-ID ile sürdürür. */
export async function streamRun(runId: string, on: (e: RunEvent) => void, signal?: AbortSignal) {
  let last = "", finished = false;
  for (let attempt = 0; attempt < 5 && !finished && !signal?.aborted; attempt++) {
    try {
      const r = await fetch(`/api/v1/runs/${runId}/events`, { headers: { "Accept-Language": uiLang(), ...(last ? { "Last-Event-ID": last } : {}) }, signal });
      if (!r.ok || !r.body) throw new Error(String(r.status));
      const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += value;
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const lines = buf.slice(0, i).split("\n"); buf = buf.slice(i + 2);
          const f = (k: string) => lines.find((l) => l.startsWith(k + ": "))?.slice(k.length + 2);
          const event = f("event"); if (!event) continue;
          last = f("id") ?? last;
          on({ event, data: JSON.parse(f("data") ?? "{}") });
          if (["run.completed", "run.failed", "run.cancelled", "run.timed_out"].includes(event)) finished = true;
        }
      }
    } catch { if (signal?.aborted) return; }
    if (!finished) await new Promise((s) => setTimeout(s, 700));
  }
}
