import { ref } from "vue";
import { dateEnUS, dateZhCN, enUS, zhCN } from "naive-ui";

/** 界面语言。zh = 中文，en = English。
 *  新增文案一律进 `src/i18n/dicts/<命名空间>.ts`，一个键同时写 zh 与 en，
 *  这样「只写了一种语言」在结构上就不可能发生。写法见 docs/i18n-guide.md。 */
export type Lang = "zh" | "en";

export type Entry = { zh: string; en: string };
type DictTable = Record<string, Entry>;

/** 语言名用各自的说法自称（中文 / English），不随界面语言变；
 *  解释性 note 是界面文案，所以存键，由渲染处 t() 展开。 */
export const LANG_OPTIONS: { key: Lang; label: string; noteKey: string }[] = [
  { key: "zh", label: "中文", noteKey: "settings.langZhNote" },
  { key: "en", label: "English", noteKey: "settings.langEnNote" },
];

const STORAGE_KEY = "iqe.ui.lang";

/** 词典按文件自动收集：新增一个页面只加一个 `dicts/<ns>.ts`，不用改这里。 */
const modules = import.meta.glob("./dicts/*.ts", { eager: true }) as Record<
  string,
  { default?: DictTable }
>;

const DICT: DictTable = {};
const HOME_FILE: Record<string, string> = {};

/** 同名键出现在两个文件里 = 后写的会静默覆盖前一个。这里不静默：登记下来，
 *  由 `npm run i18n-check`（以及页面加载时的告警）把它变成可见的失败。 */
export const i18nConflicts: string[] = [];

for (const file of Object.keys(modules).sort()) {
  const table = modules[file]?.default;
  if (!table) continue;
  for (const [key, entry] of Object.entries(table)) {
    if (DICT[key]) {
      i18nConflicts.push(`「${key}」同时在 ${HOME_FILE[key]} 与 ${file} 里定义`);
      continue;
    }
    DICT[key] = entry;
    HOME_FILE[key] = file;
  }
}

/** 已收录的键，供自检脚本对照（也便于 dev 里查「这个键到底有没有」）。 */
export const i18nKeys = Object.keys(DICT);

/** 默认中文：不跟着浏览器语言走。页面文案、既有截图与自检都按中文写，
 *  跟着浏览器语言走会让同一次部署在不同机器上长得不一样，难对账。
 *  例外：URL 上带 `?lang=zh|en` 时按它来（自检与截图要可复现）。 */
function readLang(): Lang {
  try {
    const fromUrl = new URLSearchParams(location.search).get("lang");
    if (fromUrl === "zh" || fromUrl === "en") return fromUrl;
  } catch {
    /* 非浏览器环境（自检脚本）里没有 location */
  }
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "zh" || saved === "en") return saved;
  } catch {
    /* localStorage 不可用（隐私模式）就用默认值 */
  }
  return "zh";
}

export const lang = ref<Lang>(readLang());

function applyDocumentLang(value: Lang): void {
  try {
    document.documentElement.lang = value === "zh" ? "zh-CN" : "en";
  } catch {
    /* 非浏览器环境（自检脚本）里没有 document */
  }
}

applyDocumentLang(lang.value);

export function setLang(next: Lang): void {
  lang.value = next;
  applyDocumentLang(next);
  try {
    localStorage.setItem(STORAGE_KEY, next);
  } catch {
    /* 写不进去也至少当前这一屏生效 */
  }
  // 大屏（bigscreen3d）与任何 Vue 之外的脚本可以监听这个事件共用同一个偏好。
  window.dispatchEvent(new CustomEvent<Lang>("iqe:lang", { detail: next }));
}

/** toLocaleString / toLocaleDateString 用的 locale 标签：跟随当前语言。 */
export function intlLocale(): string {
  return lang.value === "en" ? "en-GB" : "zh-CN";
}

export function isEn(): boolean {
  return lang.value === "en";
}

const warned = new Set<string>();

/** 取文案。`{name}` 是占位符：t("scans.everyUnit", { unit: "6 小时" })。
 *  没收录的键原样返回（界面上直接看见键名）——比凭空编一句译文好。 */
export function t(
  key: string,
  params?: Record<string, string | number | boolean | null>,
): string {
  const entry = DICT[key];
  if (!entry) {
    if (import.meta.env.DEV && !warned.has(key)) {
      warned.add(key);
      console.warn(`[i18n] 词典里没有这个键：${key}`);
    }
    return key;
  }
  const text = entry[lang.value];
  if (!params) return text;
  return text.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in params ? String(params[name]) : whole,
  );
}

/** Naive UI 自己的组件文案（日期选择器、分页、确认按钮…）也要跟着换。 */
export function naiveLocale() {
  return lang.value === "zh"
    ? { locale: zhCN, dateLocale: dateZhCN }
    : { locale: enUS, dateLocale: dateEnUS };
}
