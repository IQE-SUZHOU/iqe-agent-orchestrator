import type * as T from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      headers: { "content-type": "application/json" },
      ...init,
    });
  } catch (e) {
    throw new ApiError(0, `网络错误：${(e as Error).message}（orchestrator 是否在运行？）`);
  }
  if (!res.ok) {
    let detail = "";
    try {
      const body = await res.json();
      detail = typeof body?.detail === "string" ? body.detail : JSON.stringify(body);
    } catch {
      detail = await res.text().catch(() => "");
    }
    throw new ApiError(res.status, detail || `HTTP ${res.status}`);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return (await res.json()) as T;
  return (await res.text()) as unknown as T;
}

const q = (params: Record<string, string | number | undefined | null>): string => {
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") usp.set(k, String(v));
  }
  const s = usp.toString();
  return s ? `?${s}` : "";
};

export const api = {
  healthz: () => request<T.HealthStatus>("/healthz"),
  readyz: () => request<T.HealthStatus>("/readyz"),
  counters: () => request<string>("/api/counters"),

  scenarios: () => request<T.ScenarioInfo>("/api/scenarios"),
  totals: () => request<T.Totals>("/api/totals"),
  stats: () => request<T.Stats>("/api/stats"),

  scans: (limit = 8) => request<{ items: T.Scan[] }>(`/api/scans${q({ limit })}`),
  runScan: (body: {
    scenario?: string;
    lookback?: string;
    jobs_filter?: string[];
    wait?: boolean;
  }) => request<T.ScanResult>("/api/scan", { method: "POST", body: JSON.stringify(body) }),
  triggerDaily: (day?: string) =>
    request<T.DailyResult>("/api/report/daily", { method: "POST", body: JSON.stringify({ day }) }),

  cases: (f: {
    status?: string;
    signal?: string;
    plan_source?: string;
    limit?: number;
  } = {}) => request<{ items: T.CaseRow[]; count: number }>(`/api/cases${q(f)}`),
  case: (id: string) => request<{ case: T.CaseRow; plan: T.PlanRow | null; trace: T.StageRun[]; evidence: T.EvidenceItem[] }>(`/api/cases/${encodeURIComponent(id)}`),
  caseDetail: (id: string) => request<T.CaseDetail>(`/api/cases/${encodeURIComponent(id)}/detail`),
  replay: (id: string) =>
    request<{ ok: boolean; gen?: number }>(`/api/cases/${encodeURIComponent(id)}/replay`, {
      method: "POST",
    }),
  planUrl: (id: string) => `/api/cases/${encodeURIComponent(id)}/plan.yaml`,

  plans: (limit = 60) => request<{ items: T.PlanRow[] }>(`/api/plans${q({ limit })}`),
  workflows: () =>
    request<{
      items: T.Workflow[];
      registry_dir: string;
      mode_rules: Record<string, string[]>;
      path_matrix: unknown;
    }>("/api/workflows"),

  dlq: (limit = 20) => request<{ items: Record<string, unknown>[] }>(`/api/dlq${q({ limit })}`),
};
