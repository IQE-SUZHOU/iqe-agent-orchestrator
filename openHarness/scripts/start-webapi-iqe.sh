#!/usr/bin/env bash
# 起 webfetch-webapi 助手服务，并把「IQE 已发布模型池」同步成 DSH 的模型目录。
#
# 为什么要有这一步：DSH 的模型目录是**启动期装配**的（没声明的名字直接 UNKNOWN_MODEL），
# 而模型池是 IQE 设置页随时能改的。两边对上只有一个办法——启动时从网关读一次，
# 写进 DSH_IQE_MODELS，让 profile 用 `!!js` 生成 iqe-llm 的 models 清单。
# 代价：发布**新增**模型之后要重跑这个脚本（重启助手），聊天页才能点名那一份；
# 只改「哪一份是默认」（active）不需要重启，网关每次请求现读。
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
export DSH_MAX_CONCURRENT="${DSH_MAX_CONCURRENT:-1}"
export DSH_HOME="$here/.dsh"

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
