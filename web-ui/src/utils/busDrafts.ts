/**
 * Event Bus 的本机草稿：mode 粒度的「还没下发」改动，存 localStorage。
 *
 * 为什么要有草稿而不是弹窗里改完就关：下发要走 PUT（会写配置台账、可能要求
 * 重建队列），人常常是「先记下来，回头确认完再发」。草稿在列表行上以圆点提示，
 * 关弹窗不丢；下发成功后由页面清掉。
 */

import { t } from "../i18n";

const STORE_KEY = "iqe.bus.drafts.v2";

/** 可下发字段（与后端 bus_config.EDITABLE_FIELDS 对齐；队列名/交换机/绑定键/账号拆分后冻结） */
export interface BusDraft {
  prefetch?: number;
  message_ttl_ms?: number;
  dlq_exchange?: string;
  dlq_binding_key?: string;
  note?: string;
}

export type BusDrafts = Record<string, BusDraft>;

export function readDrafts(): BusDrafts {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    return raw ? (JSON.parse(raw) as BusDrafts) : {};
  } catch {
    return {};
  }
}

export function draftFor(modeKey: string): BusDraft {
  return readDrafts()[modeKey] ?? {};
}

export function saveDraft(modeKey: string, patch: BusDraft) {
  const all = readDrafts();
  all[modeKey] = { ...all[modeKey], ...patch };
  localStorage.setItem(STORE_KEY, JSON.stringify(all));
  return all;
}

export function clearDraft(modeKey: string) {
  const all = readDrafts();
  delete all[modeKey];
  localStorage.setItem(STORE_KEY, JSON.stringify(all));
  return all;
}

export function clearAllDrafts() {
  localStorage.removeItem(STORE_KEY);
}

/** 毫秒 → 人话（弹窗与列表都要用，放这里避免两处各写一份） */
export function fmtMs(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return t("util.durUnlimited");
  if (ms < 1000) return t("util.durMs", { n: ms });
  const s = ms / 1000;
  if (s < 60) return t("util.durSeconds", { n: Number.isInteger(s) ? s : s.toFixed(1) });
  const m = s / 60;
  if (m < 60) return t("util.durMinutes", { n: Number.isInteger(m) ? m : m.toFixed(1) });
  const h = m / 60;
  return t("util.durHours", { n: Number.isInteger(h) ? h : h.toFixed(1) });
}
