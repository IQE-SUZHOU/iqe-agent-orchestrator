/**
 * 聊天页的模型清单：唯一数据源是「设置 → 模型」发布的那一代（`GET /api/llm/config`）。
 *
 * 这里只管「池里有哪几份」，不存「这次选了哪一份」——选择属于会话，落在
 * `stores/chat.ts` 的 `session.model` 上。两者分开的理由：换会话不该丢选择，
 * 换选择也不该动别的会话。
 *
 * 发出去的名字分两种：
 *  - `iqe-active`：跟随默认那一份（设置页选定的 active），模型换了前端不用跟着改；
 *  - 池内名字：点名用那一份，网关原样匹配（池里允许中文与空格）。
 */
import { computed, ref } from "vue";
import { api } from "../api/client";
import { t } from "../i18n";

/** 网关的别名：永远存在，永远指向当前 active 那一份。 */
export const DEFAULT_MODEL_ALIAS = "iqe-active";

export interface ChatModelOption {
  /** 发给后端的名字（见文件头两种取值） */
  name: string;
  /** 上游真正被调用的模型串，只是给人看的提示，不参与路由 */
  upstream?: string;
  /** 设置页里被停用的那份：仍然列出来，但不可选（藏着它等于假装池里没有） */
  enabled: boolean;
  /** 是否是当前 active 那一份 */
  active: boolean;
  /** 别名项（跟随默认）：它此刻会落到哪一份，光看名字看不出来，所以单独给一份 */
  fallback?: boolean;
  /** 仅别名项有：当前默认那一份的名字（菜单里写「跟随默认：X」，与胶囊上的名字对上） */
  defaultName?: string;
}

const aliasOnly = (): ChatModelOption[] => [
  { name: DEFAULT_MODEL_ALIAS, enabled: true, active: false, fallback: true },
];

const options = ref<ChatModelOption[]>(aliasOnly());
const loaded = ref(false);
const loading = ref(false);
const error = ref<string | null>(null);
let inflight: Promise<void> | null = null;

/** 当前默认那一份的名字（池里 active 的那个键）；没有池时为空。 */
export const activeModelName = computed(() => options.value.find((o) => o.active)?.name ?? null);

/** 拉一次模型清单。重复调用共用同一次请求（页面挂载 + 打开菜单不会打两次）。 */
export function loadChatModels(): Promise<void> {
  if (inflight) return inflight;
  loading.value = true;
  error.value = null;
  inflight = (async () => {
    try {
      const res = await api.llmConfig();
      const doc = res.doc;
      const pool = doc?.models ?? {};
      const active = doc?.active ?? null;
      const list: ChatModelOption[] = [
        {
          name: DEFAULT_MODEL_ALIAS,
          upstream: active ? pool[active]?.model : doc?.defaults?.model,
          enabled: true,
          active: false,
          fallback: true,
          defaultName: active ?? doc?.defaults?.model ?? undefined,
        },
      ];
      for (const [name, p] of Object.entries(pool)) {
        list.push({
          name,
          upstream: p.model,
          enabled: p.enabled !== false,
          active: name === active,
        });
      }
      options.value = list;
      loaded.value = true;
    } catch (e) {
      // 读不到就只留「跟随默认」一项：不假装池里还有别的模型可选
      options.value = aliasOnly();
      error.value = t("chat.modelsLoadFailed", { msg: (e as Error).message });
    } finally {
      loading.value = false;
      inflight = null;
    }
  })();
  return inflight;
}

export function useChatModels() {
  return { options, loaded, loading, error, activeModelName, loadChatModels };
}
