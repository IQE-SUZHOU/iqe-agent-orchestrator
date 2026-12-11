# 工作区入口：三个自包含子项目 orchestrator/、agents/ 与 web-ui/（Vue SPA）。
# venv 默认取仓库内 .venv，没有则用 ../.venv（本演示机的现有环境）。
PY    ?= $(shell test -x .venv/bin/python && echo .venv/bin/python || echo ../.venv/bin/python)
NS     = ci-triage
PKGS   = orchestrator agents
#: 接口审计要比对的运行实例（本机或 NodePort）
ORCH_BASE ?= http://127.0.0.1:8080

#: Python 源码路径钉在「执行 make 的这个 worktree」：两个子项目都是 editable 安装，
#: 指向上一次 `make install` 的那个 worktree——多 worktree 并行时「跑测试」和「被测代码」
#: 会分家（实测踩过：改了这个分支的迁移链，跑绿的是另一个分支的）。显式导出后，
#: 每个 worktree 的 make 只可能跑到自己的源码（make src-check 可自证）。
export PYTHONPATH := $(CURDIR)/orchestrator/src:$(CURDIR)/agents/src$(if $(PYTHONPATH),:$(PYTHONPATH),)

.PHONY: help jenkins-check jenkins-install jenkins-install-one install install-dev install-hooks lint format typecheck test test-unit test-contract test-integration src-check selfcheck demos smoke ui-check bigscreen-probe bs3d-live ui-hosting i18n-check web-ui run-local deploy sync-common gen-check contract-version clean entry-check api-audit api-audit-live api-audit-update version version-show version-set build-number image-for-build

help:
	@echo "make install          安装两个 Python 子项目（editable）"
	@echo "make install-dev      上面 + 开发工具 + pre-commit 钩子"
	@echo "make web-ui           构建 Vue SPA（web-ui/ → web-ui/dist，由 orchestrator 托管）"
	@echo "make lint             ruff check（--fix）"
	@echo "make format           isort + black"
	@echo "make typecheck        mypy（两个子项目）"
	@echo "make test             单元 + 契约（离线，秒级）"
	@echo "make test-integration 端到端（需要编排层 + 12 个 mode Agent 进程在跑）"
	@echo "make ui-check         前端契约自检：页面依赖的接口形状（UI_CHECK_ARGS="--empty" 走空库边界）"
	@echo "make bigscreen-probe  大屏 WS 现场探针：首帧 snapshot / flow 节奏 / 死信帧（需运行中的编排层）"
	@echo "make bs3d-live        3D 大屏收帧自证：live.js 的帧形状与降级判定（node，不需要后端）"
	@echo "make ui-hosting       SPA 托管契约冒烟：302/深链回落/assets 直出/API 不被劫持"
	@echo "make selfcheck        八个剧本 + 计划契约离线自检（部署前门禁）"
	@echo "make demos            8 个单文件 Agent demo 全链路冒烟（需 export AMQP_URL）"
	@echo "make demos-check      只验 MQ 配置/连通/权限（不消费不发消息）"
	@echo "make run-local        本机起 13 个进程（1 编排层 + 12 个 mode，连集群 MQ/DB）"
	@echo "make sync-common      把共享层从 orchestrator 同步到 agents（两份必须字节一致）"
	@echo "make gen-check        生成物自检：modes_detail 与 nodes.json 是否与代码一致"
	@echo "make version          版本门禁：VERSION 与两个 pyproject、两个 __init__ 是否一致"
	@echo "make version-set V=   手动升版本（例 make version-set V=0.9.0），同步四处版本声明"
	@echo "make build-number     打印这次构建的构建号（= 镜像 tag 去掉 v<版本>- 之后那一段）"
	@echo "make image-for-build  按构建号找镜像：make image-for-build N=<构建号>"
	@echo "make deploy           构建镜像 → 推 Harbor → 部署 → rollout"
	@echo "make api-audit        接口文档 vs 代码 vs 前端 三方比对（离线，有改动未标注就退出 1）"
	@echo "make entry-check      shell 脚本体检：注释不许插在反斜杠续行中间（会把命令切断）"
	@echo "make api-audit-live   同上，另比对线上 OpenAPI（ORCH_BASE=... 指定实例）"
	@echo "make api-audit-update 认可现状，刷新 docs/api/openapi.snapshot.json 基线"

install:
	$(PY) -m pip install -e ./orchestrator -e ./agents

install-dev: install
	$(PY) -m pip install -e ".[dev]"
	$(PY) -m pre-commit install

install-hooks:
	$(PY) -m pre-commit install

lint:
	$(PY) -m ruff check --fix orchestrator/src agents/src tests demos orchestrator/tests agents/tests

format:
	$(PY) -m isort orchestrator/src agents/src tests demos orchestrator/tests agents/tests
	$(PY) -m black orchestrator/src agents/src tests demos orchestrator/tests agents/tests

typecheck:
	$(PY) -m mypy

test:
	$(PY) -m pytest -m "unit or contract"

test-unit:
	$(PY) -m pytest -m unit

test-contract:
	$(PY) -m pytest -m contract

test-integration:
	$(PY) -m pytest -m integration

#: 自证「这一套门跑的是哪份源码」：多 worktree 共用一个 venv 时，这句话必须能打印出来。
src-check:
	@$(PY) -c "import iqe_orchestrator as o, iqe_agents as a, iqe_orchestrator.common.paths as p; \
print('orchestrator 源码:', o.__file__); \
print('agents 源码:', a.__file__); \
print('迁移链目录:', p.migrations_dir())"

selfcheck:
	$(PY) -m iqe_agents.tools.selfcheck

demos:
	@test -n "$$AMQP_URL" || { \
	  echo "demos：未配置 MQ 地址（AMQP_URL），先配置再跑"; \
	  echo "       export AMQP_URL='amqp://<user>:<pass>@<host>:5672/<vhost>'"; \
	  echo "       现成 broker / 演示账号见 demos/README.md"; \
	  exit 2; }
	@fail=0; for f in demos/*/demo.py; do \
	  if MOCK_DELAY_MS=0:0 $(PY) "$$f" >/dev/null 2>&1; then echo "  ok   $$f"; \
	  else echo "  FAIL $$f"; fail=1; fi; \
	done; exit $$fail

demos-check:
	@test -n "$$AMQP_URL" || { \
	  echo "demos-check：未配置 MQ 地址（AMQP_URL），先配置再自检"; \
	  echo "       export AMQP_URL='amqp://<user>:<pass>@<host>:5672/<vhost>'"; \
	  echo "       现成 broker / 演示账号见 demos/README.md"; \
	  exit 2; }
	@for f in demos/*/demo.py; do $(PY) "$$f" --check || exit 2; done

smoke:
	$(PY) -m iqe_orchestrator.tools.graph_smoke

ui-check:
	$(PY) -m iqe_orchestrator.tools.api_contract_check

# 大屏 WS 现场探针（要有一个跑着的编排层）：首帧 snapshot、flow/指标节奏、死信帧。
# 用法：make bigscreen-probe [BS_ARGS="60 ws://127.0.0.1:8080/ws/bigscreen"]
bigscreen-probe:
	$(PY) -m iqe_orchestrator.tools.bigscreen_ws_probe $(BS_ARGS)

# SPA 托管契约（不连 DB / 不连 broker）：根 302、/ui/* 深链回落、服务端前缀不接管。
# 需要先 `make web-ui` 或设置 IQE_WEB_DIST 指向已构建的 dist。
ui-hosting:
	$(PY) -m iqe_orchestrator.tools.hosting_smoke

# 界面文案 i18n 自检（纯前端、离线）：zh/en 成对、键不跨文件重复、
# 页面与组件里不留硬编码中文、t("…") 引用的键都必须存在。
i18n-check:
	cd web-ui && node scripts/i18n_audit.mjs

# 大屏实时层（live.js）的离线契约自测：不连后端、不碰 broker，只验帧解析与「无真值不编造」。
bs3d-live:
	node bigscreen3d/tests/live_frames.test.mjs

web-ui:
	cd web-ui && npm install && npm run build

run-local:
	bash scripts/run_local.sh

sync-common:
	bash scripts/sync_common.sh

deploy:
	bash deploy/deploy.sh

## Jenkins 流水线体检：Groovy 转义 / sh 语法 / 参数注册，装上任务之前先过这一关
## （Jenkins 上的报错要排队跑完才看得见，而且报错行号离真正的错误很远）。
jenkins-check:
	$(PY) deploy/jenkins/check_jenkinsfiles.py

## 仓库里的 shell 脚本体检：抓「注释插在反斜杠续行中间」。这种写法把那条命令就地
## 切断——前半截只剩 `env 变量=…`（于是把整份环境打印出去），后半截变成另一条命令，
## 前面的 HOME/DSH_HOME/DSH_TOKEN 一个都不带。2026-12-11 线上助手起不来就是这一条。
entry-check:
	$(PY) tools/sh_continuation_check.py deploy scripts openHarness/scripts

## 装两个 Pipeline 任务到 Jenkins（先 export JENKINS_AUTH='jsd:<api-token>'）。
## 装之前自动体检；装完会用 sha256 自证 Jenkins 里存的脚本与源文件逐字节一致。
jenkins-install: jenkins-check
	bash deploy/jenkins/install_jobs.sh

## 只装一个：make jenkins-install-one JOB=iqe-agent-orchestrator_build-image
jenkins-install-one: jenkins-check
	bash deploy/jenkins/install_jobs.sh $(JOB)

## 生成物自检：stage-contracts.json 的 modes_detail 与 nodes.json 都是脚本产物，
## 手改会被这里拦下（详见 docs/architecture/09 §7）。
gen-check:
	$(PY) tools/gen_modes_detail.py --check
	$(PY) tools/gen_nodes_v1.py --check
	$(PY) tools/stamp_contracts.py --check
	$(PY) tools/gen_agents_yaml.py --check
	$(PY) tools/build_stamp.py check

## 版本与构建号：
##   Version  = 仓库根 VERSION 文件，只有人手动改（构建脚本只读不猜）；
##   Build Number = 每次构建自动产生，就是那次构建的镜像 tag 去掉 v<版本>- 之后那一段，
##   于是「构建号 ↔ 镜像」是恒等关系（tag = v<版本>-<构建号>，Harbor 按 tag 搜即可）。
##   make version                    门禁：VERSION 与两处 pyproject、两处 __init__ 是否一致
##   make version-set V=0.9.0        手动升版本（四处声明一起改，拒绝回退）
##   make build-number               打印这次构建的构建号
##   make image-for-build N=<构建号>  按构建号在 Harbor 找镜像（tag + digest）
version:
	$(PY) tools/build_stamp.py check
	@$(PY) tools/build_stamp.py version

version-show:
	$(PY) tools/build_stamp.py build-info

version-set:
	$(PY) tools/build_stamp.py set-version $(V)

build-number:
	$(PY) tools/build_stamp.py build-number

image-for-build:
	$(PY) tools/find_image_by_build.py --build-number $(N)

## 契约版本：版本号系统生成（UTC 时间戳），改契约必须带变更说明发布一次。
##   make contract-version NOTE="triage 增加 os_stage"   发布新版本
##   make contract-version                               只校验账本与契约是否一致
contract-version:
ifdef NOTE
	$(PY) tools/stamp_contracts.py --note "$(NOTE)"
else
	$(PY) tools/stamp_contracts.py --check
endif

## 接口文档审计：docs/api/README.md 是否跟上了代码与前端。
## 改过 app.py / web.py / web-ui/src/api 之后必须跑一次，未标注的变更会被拦下。
api-audit:
	$(PY) tools/api_doc_audit.py

api-audit-live:
	$(PY) tools/api_doc_audit.py --live $(ORCH_BASE)

## 变更已被前端确认吸收后，用它把新基线写盘（含版本号一致性检查）。
api-audit-update:
	$(PY) tools/api_doc_audit.py --update-snapshot --live $(ORCH_BASE)

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov build dist \
	  orchestrator/src/*.egg-info agents/src/*.egg-info
	find . -name __pycache__ -not -path './.git/*' -prune -exec rm -rf {} +
