#!/usr/bin/env bash
# 起 webfetch-webapi 助手服务，并把「IQE 已发布模型池」同步成 DSH 的模型目录。
#
# 为什么要有这一步：DSH 的模型目录来自 provider 的 models 清单（没声明的名字直接 UNKNOWN_MODEL），
# 而模型池是 IQE 设置页随时能改的。启动时先从网关读一次，写进 DSH_IQE_MODELS，
# 让 profile 用 `!!js` 生成 iqe-llm 的 models 清单——这样助手一起来就有一份对得上的目录。
# 发布**新增**模型之后不用再重跑这个脚本：profiles/webfetch-webapi/model-catalog-sync.mjs
# 会轮询网关、把新池写进运行中的那一行，免重启就能点名（证明：scripts/test-model-catalog-sync.sh）。
# 这一步仍然留着，两个用处：插件没挂上或被关掉时至少有启动期的目录；以及那份 `!!js` 表达式
# 在下次解析（重启）时看到的也是同一份池。只改「哪一份是默认」（active）本来就不用重启。
#
# 用法（前台）：  scripts/start-webapi-iqe.sh
# 用法（后台）：  setsid nohup scripts/start-webapi-iqe.sh > .dsh/logs/webapi.log 2>&1 &
#
# 环境变量（都有缺省）：
#   IQE_ORCH_HOST=127.0.0.1:8081  编排层地址（网关就在它的 /api/llm/gateway/v1）
#   DSH_WEB_PORT=3403             助手端口
#   DSH_TOKEN=                    Bearer 白名单（逗号分隔）；空 = 仅 loopback 免鉴权
#   DSH_LLM_MODEL=iqe-active      默认模型名（iqe-active = 设置页选定的那一份）
#   DSH_IQE_MODELS=               手工指定模型清单（JSON 数组），给了就不再问网关
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" # openHarness/
cd "$here"

set -a; . .dsh/env.sh; set +a

export IQE_ORCH_HOST="${IQE_ORCH_HOST:-127.0.0.1:8081}"
export DSH_LLM_PROVIDER="${DSH_LLM_PROVIDER:-iqe-llm}"
export DSH_LLM_MODEL="${DSH_LLM_MODEL:-iqe-active}"
export DSH_WEB_PORT="${DSH_WEB_PORT:-3403}"
export DSH_MAX_CONCURRENT="${DSH_MAX_CONCURRENT:-2}"
export DSH_HOME="$here/.dsh"

# 技能文档里的 <BASE> 换成实际主机：助手只有 skill + web_fetch，占位符留着，它就只能照形状猜
# （线上实测猜出 orchestrator:8080 撞白名单）。与容器入口用的是同一支脚本，本机保持同一口径。
if [ -z "${DSH_IQE_SKILLS:-}" ]; then
  if bash "$here/scripts/render-skills.sh" "$here/skills" "$here/.dsh/skills" "http://${IQE_ORCH_HOST}"; then
    export DSH_IQE_SKILLS="$here/.dsh/skills"
  else
    echo "[start-webapi] 技能渲染失败：改用仓库里的 skills（文本里会留着 <BASE>）" >&2
  fi
fi

# 池名 → DSH 模型目录。拉不到就留空：profile 会退回「只有 iqe-active」，
# 聊天页照样能用「跟随默认」，只是不能点名别的——比启动不起来强。
if [ -z "${DSH_IQE_MODELS:-}" ]; then
  DSH_IQE_MODELS=$(python3 - "$IQE_ORCH_HOST" <<'PY'
import json, sys, urllib.request

host = sys.argv[1]
try:
    with urllib.request.urlopen(f"http://{host}/api/llm/gateway/v1/models", timeout=3) as resp:
        data = json.load(resp)
except Exception:
    sys.exit(0)

names = [d.get("id") for d in data.get("data", []) if isinstance(d.get("id"), str) and d.get("id")]
# iqe-active 由 profile 自己补在最前面，这里不重复送
names = [n for n in names if n != "iqe-active"]
print(json.dumps([{"id": n, "name": n} for n in names], ensure_ascii=False))
PY
  ) || DSH_IQE_MODELS=""
fi
export DSH_IQE_MODELS

echo "webapi: provider=${DSH_LLM_PROVIDER} model=${DSH_LLM_MODEL} port=${DSH_WEB_PORT} pool=${DSH_IQE_MODELS:-（只有 iqe-active）}" >&2
exec ./runtime/bin/dsh --profile webfetch-webapi
