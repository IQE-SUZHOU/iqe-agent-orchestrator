import { ref } from "vue";
import { api } from "../api/client";

/** 运行态共享快照（/readyz + /api/config）：聊天页页头、工作台、设置页共用，避免重复请求。 */
export const ready = ref<boolean | null>(null);
export const healthNote = ref<string | null>(null);
export const planMode = ref<string | null>(null);
export const scanIntervalS = ref<number | null>(null);
export const reproEnabled = ref<boolean | null>(null);
export const ticketAutocreate = ref<boolean | null>(null);
export const startedAt = ref<string | null>(null);
export const workflowCount = ref<number | null>(null);

let inflight: Promise<void> | null = null;

export function refreshRuntime(force = false): Promise<void> {
  if (inflight && !force) return inflight;
  inflight = (async () => {
    try {
      const [r, c] = await Promise.all([api.readyz(), api.config()]);
      ready.value = r.status === "ok" || r.status === "ready";
      startedAt.value = r.started_at ?? null;
      workflowCount.value = r.workflows ?? null;
      planMode.value = c.plan_mode;
      scanIntervalS.value = c.scan_interval_s;
      reproEnabled.value = c.repro_enabled;
      ticketAutocreate.value = c.ticket_autocreate;
      healthNote.value = null;
    } catch (e) {
      ready.value = false;
      healthNote.value = (e as Error).message;
    } finally {
      inflight = null;
    }
  })();
  return inflight;
}
