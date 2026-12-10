/**
 * render-skills.test.mjs — 钉住「注入主机 = 替换进模型读的文本，不是留占位符让它猜」。
 *
 * 与 deploy/allinone/entrypoint.sh、scripts/start-webapi-iqe.sh 用的是同一支脚本：
 * 两条启动路径都必须让技能文档里的 `<BASE>` 变成这一实例真实的编排层地址。
 * 现场证据：线上助手那一轮照着「形如 http://<编排层服务名>:8080」拼出 orchestrator:8080，
 * 被白名单拒绝（放行的其实是 127.0.0.1:8080），API 侧自证整段丢掉。
 *
 * 要钉的三件事：
 *   1. 产物里 `<BASE>` 必须一个不剩（残留就等于 bug 还在原地）；
 *   2. 源目录不能被就地改——仓库里那份是要进 git 的，占位符必须留着；
 *   3. 换不干净时这份产物不许落地（调用方退回镜像里的技能树，别指向半成品）。
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync, existsSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

const HERE = path.dirname(new URL(import.meta.url).pathname)
const RENDER = path.join(HERE, '..', 'scripts', 'render-skills.sh')
const REPO_SKILLS = path.join(HERE, '..', 'skills')

function fixture(files) {
  const dir = mkdtempSync(path.join(tmpdir(), 'oh-render-'))
  for (const [rel, text] of Object.entries(files)) {
    const abs = path.join(dir, rel)
    mkdirSync(path.dirname(abs), { recursive: true })
    writeFileSync(abs, text, 'utf8')
  }
  return dir
}

function run(src, dst, base) {
  try {
    const out = execFileSync('bash', [RENDER, src, dst, base], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] })
    return { code: 0, out }
  } catch (e) {
    return { code: e.status ?? 1, out: `${e.stdout ?? ''}${e.stderr ?? ''}` }
  }
}

test('<BASE> 换成真实地址；源目录里那份占位符原样留着', () => {
  const src = fixture({
    'iqe-api/SKILL.md': 'GET <BASE>/readyz\nGET <BASE>/api/tasks?limit=20\n将要执行：POST <BASE>/api/scan\n',
    'db/SKILL.md': '这里没有主机：GET http://db/orch/tables\n',
  })
  const dst = path.join(path.dirname(src), 'out')
  const r = run(src, dst, 'http://127.0.0.1:8081')
  assert.equal(r.code, 0, `渲染失败：${r.out}`)
  assert.match(r.out, /<BASE> → http:\/\/127\.0\.0\.1:8081/)

  const rendered = readFileSync(path.join(dst, 'iqe-api/SKILL.md'), 'utf8')
  assert.ok(rendered.includes('GET http://127.0.0.1:8081/readyz'), '只读序列没换成本实例地址')
  assert.ok(rendered.includes('POST http://127.0.0.1:8081/api/scan'), '确认话术里的 URL 没换：用户看到的地址与实际调的不是一个')
  assert.ok(!rendered.includes('<BASE>'), '产物里还留着占位符')
  // 没主机的那份也要原样搬过去，别被"顺手改一下"。
  assert.equal(readFileSync(path.join(dst, 'db/SKILL.md'), 'utf8'), '这里没有主机：GET http://db/orch/tables\n')
  // 源目录必须还是占位符：这份进 git，换死它就等于把某个环境的地址写进仓库。
  assert.ok(readFileSync(path.join(src, 'iqe-api/SKILL.md'), 'utf8').includes('<BASE>'), '源目录被就地改了')
  rmSync(src, { recursive: true, force: true })
  rmSync(dst, { recursive: true, force: true })
})

test('输出目录不能就是源目录（那等于就地改仓库里的技能文档）', () => {
  const src = fixture({ 'a/SKILL.md': 'GET <BASE>/readyz\n' })
  const r = run(src, src, 'http://127.0.0.1:8081')
  assert.equal(r.code, 2, '同目录也允许，就会把占位符从 git 里改掉')
  assert.ok(readFileSync(path.join(src, 'a/SKILL.md'), 'utf8').includes('<BASE>'))
  rmSync(src, { recursive: true, force: true })
})

test('换不干净就不落地：产物不存在，调用方退回原来的技能树', () => {
  const src = fixture({
    'a/SKILL.md': 'GET <BASE>/readyz\n',
    'a/notes.txt': '这个附件里也写着 <BASE>/api/tasks\n', // 非 .md：脚本只改 .md，残留必须让它整个产物作废
  })
  const dst = path.join(path.dirname(src), 'out')
  const r = run(src, dst, 'http://127.0.0.1:8081')
  assert.equal(r.code, 1, `残留占位符却当成功：${r.out}`)
  assert.match(r.out, /不落这份产物/)
  assert.ok(!existsSync(dst), '失败的产物落了地，DSH_IQE_SKILLS 就会指向一棵半成品')
  rmSync(src, { recursive: true, force: true })
})

test('仓库里真实那套技能渲染得干净（文档改完不许留漏网的占位符）', () => {
  const dst = path.join(mkdtempSync(path.join(tmpdir(), 'oh-render-real-')), 'skills')
  const r = run(REPO_SKILLS, dst, 'http://127.0.0.1:8081')
  assert.equal(r.code, 0, `真实技能树渲染失败：${r.out}`)

  const api = readFileSync(path.join(dst, 'iqe-orchestrator-api', 'SKILL.md'), 'utf8')
  assert.ok(api.includes('GET http://127.0.0.1:8081/readyz'), '身份自证那一跳还是占位符，模型只能猜')
  assert.ok(!api.includes('<BASE>'), 'api 技能里仍有占位符')
  const ops = readFileSync(path.join(dst, 'iqe-ops-actions', 'SKILL.md'), 'utf8')
  assert.ok(ops.includes('POST http://127.0.0.1:8081/api/scan'), '写操作的确认话术里没有真实地址')
  assert.ok(!ops.includes('编排层服务名') || !ops.includes('http://<'), '还在教模型自己拼服务名')
  // 仓库里那两份必须仍然带占位符：换死就把某一形态写进 git 了。
  const repoApi = readFileSync(path.join(REPO_SKILLS, 'iqe-orchestrator-api', 'SKILL.md'), 'utf8')
  assert.ok(repoApi.includes('<BASE>'), '仓库里的占位符被改掉了：另一套形态就没法复用这份技能')
  rmSync(path.dirname(dst), { recursive: true, force: true })
})
