/** AILON TypeScript SDK (Node 20+ and browser). Do not put an API key in the browser; use the widget on websites. */
import { createHmac, timingSafeEqual } from "node:crypto";

export type RunOptions = { conversationId?: string; metadata?: Record<string, unknown>; idempotencyKey?: string };
export type RunEvent = { id?: string; event: string; data: any };
export type Run = { id: string; status: string; output: { content: string; sources: string[] } | null; error: { code: string; message: string } | null; trace_id: string; [k: string]: unknown };
export class AilonError extends Error {
  constructor(public status: number, public code: string, message: string, public requestId = "", public details: Record<string, unknown> = {}) { super(`${code}: ${message}`); }
}
const END = new Set(["run.completed", "run.failed", "run.cancelled", "run.timed_out"]);

export class Ailon {
  private base: string;
  private headers: Record<string, string>;
  constructor(baseUrl: string, auth: { apiKey: string } | { token: string }, private fetcher: typeof fetch = fetch) {
    this.base = baseUrl.replace(/\/$/, "") + "/api/v1";
    this.headers = "apiKey" in auth ? { "X-API-Key": auth.apiKey } : { Authorization: `Bearer ${auth.token}` };
  }
  async request<T = any>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
    const r = await this.fetcher(this.base + path, { method, headers: { ...this.headers, ...(body !== undefined ? { "Content-Type": "application/json" } : {}), ...headers }, ...(body !== undefined ? { body: JSON.stringify(body) } : {}) });
    const data: any = r.status === 204 ? undefined : await r.json().catch(() => ({}));
    if (!r.ok) throw new AilonError(r.status, data?.error?.code ?? "HTTP_ERROR", data?.error?.message ?? r.statusText, data?.error?.request_id, data?.error?.details);
    return data;
  }
  private start(agentId: string, text: string, o: RunOptions) {
    return this.request<{ run_id: string; trace_id: string }>("POST", `/agents/${agentId}/runs`, { input: { type: "text", content: text }, conversation_id: o.conversationId ?? null, metadata: o.metadata ?? {} }, o.idempotencyKey ? { "Idempotency-Key": o.idempotencyKey } : {});
  }
  agents = {
    list: (projectId: string) => this.request<{ items: any[] }>("GET", `/agents?project_id=${projectId}&page_size=100`).then((r) => r.items),
    create: (projectId: string, definition: Record<string, unknown>) => this.request("POST", `/projects/${projectId}/agents`, definition),
    update: (agentId: string, changes: Record<string, unknown>) => this.request("PATCH", `/agents/${agentId}`, changes),
    deploy: (agentId: string, version: number, environment = "production") => this.request<{ deployment_id: string }>("POST", `/agents/${agentId}/deployments`, { version, environment }),
    start: (agentId: string, text: string, o: RunOptions = {}) => this.start(agentId, text, o),
    run: async (agentId: string, text: string, o: RunOptions = {}): Promise<Run> => { const { run_id } = await this.start(agentId, text, o); for await (const _ of this.events(run_id)) { /* bitişi bekle */ } return this.request<Run>("GET", `/runs/${run_id}`); },
  };
  workflows = {
    create: (projectId: string, definition: Record<string, unknown>) => this.request("POST", "/workflows", { project_id: projectId, definition }),
    run: (workflowId: string, input: Record<string, unknown> = {}) => this.request<{ run_id: string }>("POST", `/workflows/${workflowId}/runs`, { input }),
    getRun: (runId: string) => this.request("GET", `/workflow-runs/${runId}`),
  };
  /** SSE events; resumes with Last-Event-ID if the connection drops. */
  async *events(runId: string): AsyncGenerator<RunEvent> {
    let last = "";
    for (let failures = 0; failures < 5; failures++) {
      try {
        const r = await this.fetcher(`${this.base}/runs/${runId}/events`, { headers: { ...this.headers, ...(last ? { "Last-Event-ID": last } : {}) } });
        if (r.status >= 400 && r.status < 500) throw new AilonError(r.status, "HTTP_ERROR", r.statusText);
        if (r.body) {
          const reader = r.body.pipeThrough(new TextDecoderStream()).getReader(); let buf = "";
          for (;;) {
            const { value, done } = await reader.read(); if (done) break;
            buf += value; let i: number;
            while ((i = buf.indexOf("\n\n")) >= 0) {
              const lines = buf.slice(0, i).split("\n"); buf = buf.slice(i + 2);
              const f = (k: string) => lines.find((l) => l.startsWith(k + ": "))?.slice(k.length + 2), event = f("event");
              if (!event) continue;
              last = f("id") ?? last; failures = 0;
              yield { id: last, event, data: JSON.parse(f("data") ?? "{}") };
              if (END.has(event)) return;
            }
          }
        }
      } catch (e) { if (e instanceof AilonError) throw e; }
      await new Promise((s) => setTimeout(s, Math.min(5000, 500 * 2 ** failures)));
    }
    throw new AilonError(0, "STREAM_LOST", "The event stream could not be resumed.");
  }
}

/** Verifies X-AILON-Signature; body must be the raw request body. */
export function verifyWebhook(secret: string, signature: string, body: string | Uint8Array, toleranceSeconds = 300): boolean {
  const p = Object.fromEntries(signature.split(",").map((x) => x.split("=", 2) as [string, string])), ts = Number(p.t);
  if (!Number.isFinite(ts) || Math.abs(Date.now() / 1000 - ts) > toleranceSeconds) return false;
  const good = createHmac("sha256", secret).update(`${ts}.`).update(body).digest(), got = Buffer.from(p.v1 ?? "", "hex");
  return good.length === got.length && timingSafeEqual(good, got);
}
