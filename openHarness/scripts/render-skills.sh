#!/usr/bin/env bash
# render-skills.sh — 把技能文档里的 <BASE> 换成本实例真实的编排层地址，产出一份可写的技能树。
#
# 为什么要有这一步（2026-12-10 线上实测）：这个运行时里助手只有 `skill` 与 `web_fetch` 两个工具，
# 「编排层在哪」除了写进它读到的文本，没有任何通道能告诉它。技能原文写的是
# 「唯一可用主机由宿主注入：形如 `http://<编排层服务名>:8080`」「照抄 `<BASE>` 换成注入的 host」——
# 可它从来没见过那个 host，于是照形状猜了一个：
#     web_fetch http://orchestrator:8080/readyz
#     → Error: host "orchestrator" is not in siteops allowHosts
# 而助手与编排层合并进同一个 pod 之后，真正放行的恰恰是 `127.0.0.1:8080`（技能原文甚至还写着
# 「别试 localhost/127.0.0.1」——那句是分开部署那套形态留下的，现在正好把它从唯一走得通的路推开）。
# 结论：注入 = 替换进它读的文本，不是留个占位符让模型猜。
#
# 用法：render-skills.sh <技能源目录> <输出目录> <base_url>
#   例：render-skills.sh /app/openHarness/skills /data/dsh-home/skills http://127.0.0.1:8080
# 输出目录每次重建：镜像换了技能就跟着换，不留上一次的副本。
# 退出码：0 成功 / 1 失败 / 2 参数不对。换干净是硬要求——残留 <BASE> 就是把这个 bug 留在原地。
set -u

SRC="${1:-}"
DST="${2:-}"
BASE="${3:-}"

if [ -z "$SRC" ] || [ -z "$DST" ] || [ -z "$BASE" ] || [ ! -d "$SRC" ]; then
  echo "用法：render-skills.sh <技能源目录> <输出目录> <base_url>" >&2
  exit 2
fi
if [ "$(cd "$SRC" && pwd)" = "$(cd "$DST" 2>/dev/null && pwd)" ]; then
  # 源和目标是同一个目录就等于就地改仓库里的技能文档：那份是要进 git 的，占位符必须留着。
  echo "输出目录不能就是源目录（会把占位符从仓库里改掉）" >&2
  exit 2
fi

# sed 替换串里 & 表示"匹配到的文本"，URL 里出现就转义掉。
BASE_SED=${BASE//&/\\&}

TMP="$DST.tmp.$$"
rm -rf "$TMP"
mkdir -p "$TMP" || { echo "临时目录建不出来：$TMP" >&2; exit 1; }
cp -R "$SRC"/. "$TMP"/ || { echo "技能树拷贝失败：$SRC → $TMP" >&2; rm -rf "$TMP"; exit 1; }

changed=0
while IFS= read -r f; do
  case "$f" in *.md) ;; *) continue ;; esac
  if grep -q '<BASE>' "$f"; then
    sed -i "s|<BASE>|$BASE_SED|g" "$f"
    changed=$((changed + 1))
  fi
done < <(find "$TMP" -type f)

left=$(grep -rl '<BASE>' "$TMP" 2>/dev/null | wc -l | tr -d ' ')
if [ "$left" != "0" ]; then
  # 换干净才算成：残留 <BASE> 就是把这个 bug 原样留在原地。这份半成品不落地，调用方去用它原来的技能树。
  grep -rn '<BASE>' "$TMP" 2>/dev/null | head -4 >&2
  rm -rf "$TMP"
  echo "还有 $left 个文件的 <BASE> 没换掉：不落这份产物" >&2
  exit 1
fi

# 到这一步才动目标目录：失败时目标要么保持原样，要么由调用方退回镜像里的技能树。
mv "$TMP" "$DST" || { echo "落产物失败：$TMP → $DST" >&2; rm -rf "$TMP"; exit 1; }
echo "技能渲染：$changed 个文件里的 <BASE> → $BASE"
