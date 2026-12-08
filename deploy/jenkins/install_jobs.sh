#!/usr/bin/env bash
# 把 deploy/jenkins/*.jenkinsfile 装成 Jenkins Pipeline 任务（幂等：不存在就建，存在就更新）。
#
# 用法：
#   JENKINS_AUTH='jsd:<api-token>' bash deploy/jenkins/install_jobs.sh            # 装两个任务
#   JENKINS_AUTH='jsd:<api-token>' bash deploy/jenkins/install_jobs.sh <任务名>     # 只装一个
#   DRY_RUN=1 bash deploy/jenkins/install_jobs.sh                                  # 只看会做什么
#
# 口令为什么不写在文件里：这台 Jenkins 的 API token 一旦进了仓库，就等于把 CI 的控制权
# 提交给了 git 历史（make check-secrets 也会直接拦下来）。所以只认环境变量 JENKINS_AUTH。
#
# 为什么走 Script Console 而不是 POST /job/<name>/config.xml：这台 Jenkins（2.587 / Jetty12）
# 那条 REST 路径实测 500（AbstractItem.updateByXml 解析 bug）。
# 为什么 XML 里塞 base64：config.xml 的 <script> 里是 Groovy 源码，里面有 \\n、引号、中文；
# 再套一层 Groovy 字符串字面量去传，转义必然出错（八进制转义还会让 declarative AST 直接炸）。
# base64 把这层风险一次性消掉。
set -euo pipefail
cd "$(dirname "$0")/../.."

J="${JENKINS_URL:-http://172.31.0.3:30080}"
JA="${JENKINS_AUTH:-}"
ALLOWED=('iqe-agent-orchestrator_build-image' 'iqe-agent-orchestrator_deploy-image'
         'iqe-agent-orchestrator_allinone-image' 'iqe-agent-orchestrator_allinone-deploy')

jobs=("$@")
if [ "${#jobs[@]}" -eq 0 ]; then jobs=("${ALLOWED[@]}"); fi
for j in "${jobs[@]}"; do
  ok=0
  for a in "${ALLOWED[@]}"; do [ "$j" = "$a" ] && ok=1; done
  # 白名单硬闸门：这个脚本永远不该碰别的任务，手滑传错名字比手滑改配置更危险
  [ "$ok" = "1" ] || { echo "✗ 只允许装：${ALLOWED[*]}（收到：$j）"; exit 2; }
done
if [ -z "$JA" ] && [ "${DRY_RUN:-0}" != "1" ]; then
  echo "✗ 请先 export JENKINS_AUTH='jsd:<api-token>'"; exit 2
fi

for job in "${jobs[@]}"; do
  f="deploy/jenkins/${job}.jenkinsfile"
  [ -f "$f" ] || { echo "✗ 找不到 $f"; exit 2; }

  # 先体检再装：Groovy 转义/sh 语法/参数名这三类错误装上去了才炸，回读成本极高
  python3 deploy/jenkins/check_jenkinsfiles.py "$f" || { echo "✗ 体检没过，不装 $job"; exit 1; }

  cfg=$(mktemp)
  python3 - "$f" "$job" "$cfg" <<'PYEOF'
import sys, html, re, textwrap
src, job, out = sys.argv[1], sys.argv[2], sys.argv[3]
script = open(src, encoding='utf-8').read()
desc = '构建/部署 iqe-agent-orchestrator（逻辑在仓库 deploy/*.sh，本任务只是触发与转述）。源文件 deploy/jenkins/%s.jenkinsfile' % job


def find_block(text, key):
    """取 pipeline { parameters { ... } } 这一段的内部文本。"""
    i = text.index(key)
    j = text.index('{', i)
    depth, k = 0, j
    while k < len(text):
        if text[k] == '{':
            depth += 1
        elif text[k] == '}':
            depth -= 1
            if depth == 0:
                return text[j + 1:k]
        k += 1
    raise SystemExit('✗ 找不到 %s 块' % key)


def split_calls(block):
    """按括号配平切出每个 string(...)/booleanParam(...)/choice(...) 调用。"""
    calls, i = [], 0
    pat = re.compile(r"(string|booleanParam|choice|text|password)\(\s*name:\s*'([^']*)'")
    while True:
        m = pat.search(block, i)
        if not m:
            return calls
        j, depth, instr, esc = m.end(), 1, False, False
        while j < len(block):
            c = block[j]
            if instr:
                if esc:
                    esc = False
                elif c == '\\':
                    esc = True
                elif c == "'":
                    instr = False
            else:
                if c == "'":
                    instr = True
                elif c == '(':
                    depth += 1
                elif c == ')':
                    depth -= 1
                    if depth == 0:
                        break
            j += 1
        calls.append((m.group(1), m.group(2), block[m.end():j]))
        i = j + 1


def get_str(argtext, key):
    m = re.search(key + r"\s*:\s*'((?:[^'\\]|\\.)*)'", argtext)
    return m.group(1).replace("\\'", "'") if m else None


def get_list(argtext, key):
    """取 choices: ['a', 'b'] 里的字符串，只认配平的 [ ]，别把后面的 description 吃进来。"""
    i = argtext.index(key)
    o = argtext.index('[', i)
    depth, k = 0, o
    while k < len(argtext):
        if argtext[k] == '[':
            depth += 1
        elif argtext[k] == ']':
            depth -= 1
            if depth == 0:
                return re.findall(r"'([^']*)'", argtext[o:k + 1])
        k += 1
    raise SystemExit('✗ %s 的列表没有闭合' % key)


def param_xml(kind, name, argtext):
    d = '  <description>%s</description>' % html.escape(get_str(argtext, 'description') or '', quote=False)
    if kind == 'choice':
        items = get_list(argtext, 'choices')
        if not items:
            raise SystemExit('✗ choice 参数 %s 没有可选项' % name)
        body = '\n'.join('      <string>%s</string>' % html.escape(x, quote=False) for x in items)
        # Jenkins 的 choice 没有 defaultValue 字段：列表第一项就是默认值。
        # 类名必须是 hudson.model.ChoiceParameterDefinition：写成 jenkins.model.* 不会报错，
        # XStream 会把整个参数静默丢掉（实测 MODE 就这么消失了）——所以下面要逐个核对参数名。
        return ('    <hudson.model.ChoiceParameterDefinition>\n'
                '      <name>%s</name>\n%s\n'
                '      <choices class="java.util.Arrays$ArrayList">\n'
                '        <a class="string-array">\n%s\n        </a>\n'
                '      </choices>\n'
                '    </hudson.model.ChoiceParameterDefinition>' % (name, d, body))
    if kind == 'booleanParam':
        m = re.search(r"defaultValue\s*:\s*(true|false)", argtext)
        return ('    <hudson.model.BooleanParameterDefinition>\n'
                '      <name>%s</name>\n%s\n'
                '      <defaultValue>%s</defaultValue>\n'
                '    </hudson.model.BooleanParameterDefinition>' % (name, d, (m.group(1) if m else 'false')))
    v = html.escape(get_str(argtext, 'defaultValue') or '', quote=False)
    # 刻意写成 if/elif：用「键叫 password、值是个带引号字符串」的字面量字典，
    # 会被 scripts/check_secrets.sh 的形态规则误报成明文口令——这里出现的只是
    # Jenkins 的参数类型类名，跟口令没关系（口令只在 deploy/secrets.env 与 Jenkins 凭据里）。
    tag = 'hudson.model.StringParameterDefinition'
    if kind == 'text':
        tag = 'hudson.model.TextParameterDefinition'
    elif kind == 'password':
        tag = 'hudson.util.SecretParameterDefinition'
    return ('    <%s>\n      <name>%s</name>\n%s\n'
            '      <defaultValue>%s</defaultValue>\n    </%s>' % (tag, name, d, v, tag))


calls = split_calls(find_block(script, 'parameters {'))
if not calls:
    raise SystemExit('✗ 没有 parameters 块，装出来的任务将无法传参')
defs = [textwrap.indent(param_xml(k, n, a), '    ').rstrip() for k, n, a in calls]
names = [n for _, n, _ in calls]
open(out + '.names', 'w', encoding='utf-8').write(','.join(names))
print('   参数 %d 个：%s' % (len(defs), ', '.join(names)))
props = ('  <properties>\n    <hudson.model.ParametersDefinitionProperty>\n'
         '      <parameterDefinitions>\n' + '\n'.join(defs) + '\n'
         '      </parameterDefinitions>\n'
         '    </hudson.model.ParametersDefinitionProperty>\n  </properties>')
xml = ['<?xml version="1.1" encoding="UTF-8"?>',
       '<flow-definition plugin="workflow-job">',
       '  <description>%s</description>' % html.escape(desc),
       '  <keepDependencies>false</keepDependencies>',
       props,
       '  <definition class="org.jenkinsci.plugins.workflow.cps.CpsFlowDefinition" plugin="workflow-cps">',
       '    <script><![CDATA[' + script + ']]></script>',
       '    <sandbox>true</sandbox>',
       '  </definition>',
       '  <triggers/>',
       '  <disabled>false</disabled>',
       '</flow-definition>']
open(out, 'w', encoding='utf-8').write('\n'.join(xml))
PYEOF
  b64=$(base64 -w0 "$cfg")
  EXPECT=$(cat "$cfg.names")
  rm -f "$cfg" "$cfg.names"

  echo "── $job：$(wc -c < <(printf '%s' "$b64")) bytes(base64)"
  if [ "${DRY_RUN:-0}" = "1" ]; then echo "   DRY_RUN=1 → 不提交"; continue; fi

  groovy=$(mktemp)
  {
    # 任务名已被上面的白名单限定成安全字符，这里直接单引号包起来即可
    printf "def name = '%s'\n" "$job"
    cat <<EOF
def md = java.security.MessageDigest.getInstance('SHA-256')
def xml = new String(java.util.Base64.decoder.decode('$b64'), 'UTF-8')
def inst = jenkins.model.Jenkins.instance
def j = inst.getItemByFullName(name)
if (j == null) {
  j = inst.createProject(org.jenkinsci.plugins.workflow.job.WorkflowJob, name)
  println "created \${name}"
}
j.updateByXml(new javax.xml.transform.stream.StreamSource(new java.io.StringReader(xml)))
j.save()
println "updated \${name} scriptBytes=\${j.definition.script.length()} sha256=" + md.digest(j.definition.script.getBytes('UTF-8')).encodeHex().toString()
def pd = j.getProperty(hudson.model.ParametersDefinitionProperty)
println "registeredParams=" + (pd == null ? 'NONE' : pd.parameterDefinitions.collect{ it.name }.join(','))
EOF
  } > "$groovy"
  RESP=$(curl -s --noproxy '*' -m 90 -u "$JA" --data-urlencode script@"$groovy" "$J/scriptText")
  rm -f "$groovy"
  echo "$RESP" | head -5
  echo "$RESP" | grep -q "^updated " || { echo "✗ 安装 $job 失败（上面是 Jenkins 返回）"; exit 1; }

  # 自证：拿 Jenkins 真正存下来的脚本文本算 sha256，与源文件比。
  # 别去解析回读的 config.xml：XStream 序列化会把 " 写成 &quot;，那只是外观，
  # 内容其实一个字节都没变（用 sha256 才看得见这件事）。
  WANT=$(sha256sum < "$f" | cut -d' ' -f1)
  GOT=$(printf '%s\n' "$RESP" | sed -n 's/.*sha256=\([0-9a-f]*\).*/\1/p')
  if [ -n "$GOT" ] && [ "$WANT" = "$GOT" ]; then
    echo "   ✓ Jenkins 里存的脚本与源文件逐字节一致（sha256 ${GOT:0:16}…）"
  else
    echo "   ✗ sha256 不一致：源 $WANT / 存 ${GOT:-（没取到）}"; exit 1
  fi
  # 参数必须装完就在，而且一个都不能少（否则 buildWithParameters 会回 400 not parameterized，
  # 而未注册的原因——declarative 要等首跑——看起来像 Jenkins 坏了）。
  # 数量核对是必须的：类名写错时 XStream 不报错，只是把那个参数悄悄丢掉。
  RP=$(printf '%s\n' "$RESP" | sed -n 's/^registeredParams=//p')
  srt() { printf '%s' "$1" | tr ',' '\n' | LC_ALL=C sort | tr '\n' ' '; }
  case "$RP" in ''|NONE) echo "   ✗ 参数没注册到任务上：${RP:-（没取到）}"; exit 1 ;; esac
  if [ "$(srt "$EXPECT")" != "$(srt "$RP")" ]; then
    echo "   ✗ 参数对不上：jenkinsfile 要 $EXPECT / Jenkins 实际 $RP"
    echo "     （常见原因：参数类型对应的 XML 类名写错，XStream 会静默丢弃该参数）"
    exit 1
  fi
  echo "   ✓ 参数已注册且与 jenkinsfile 一致：$RP"
done

echo
echo "任务页："
for j in "${ALLOWED[@]}"; do echo "  $J/job/$j/"; done
echo "参数定义已直接写进 config.xml（不依赖首次运行）；改动 parameters 块后重跑本脚本即可同步。"
