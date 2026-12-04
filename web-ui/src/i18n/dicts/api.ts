/** 接口层（api/client.ts）的文案。
 *  后端返回的 detail / JSON 字段名一律原样显示，这里只放我们自己拼的话。 */
const dict = {
  "api.netError": {
    zh: "网络错误：{msg}（orchestrator 是否在运行？）",
    en: "Network error: {msg} (is the orchestrator running?)",
  },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
