/** taskid 的读法（ grammar 的真源在后端 common/ids.py，这里只做展示用的拆解）。
 *
 *  换代后的 taskid 是三段：task_<32 位时间戳>_<16 位下发随机>。
 *  - 第 2 段是「这次下发给 monitor 的触发」：同一轮下发的任务共用同一段（单 job 那轮是 0）。
 *  - 老形状（换代前生成的 ULID）没有第 2 段，返回 null，界面上照实说「历史 id」。
 *
 *  拿这一段去 GET /api/trigger/{rand16} 能反查整批；在「任务」页的搜索框里搜它也能命中整批
 *  （因为它是这批 taskid 的共同子串）。 */
export function triggerRandOf(taskId: string | null | undefined): string | null {
  const seg = (taskId ?? "").split("_");
  if (seg.length >= 3) {
    const tail = seg[seg.length - 1];
    if (/^[0-9a-f]{16}$/.test(tail)) return tail;
  }
  return null;
}
