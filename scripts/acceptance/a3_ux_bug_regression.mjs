/**
 * UX 优化与 Bug 修复回归验收（隔离后端 + 真实模式前端 + Playwright）。
 *
 * 覆盖：
 * - 优化页面空/有数据/异常状态与关键文案断言（工作台、智能日程、AI 助手、求职复盘）；
 * - Bug1/3：多个岗位连续分析、新建对话不被旧交接拉回、目标会话精确打开；
 * - Bug2：多个投递交替交接、目标会话精确匹配、会话加载失败明确提示且不静默切换；
 * - Bug4：简历未保存 dirty、取消离开保留、版本/上传入口提醒、beforeunload、保存失败保持、保存成功清除；
 * - Bug5：旧版本删除返回 409，前端提示数据已变化并重新加载，再次确认后删除成功。
 *
 * 用法：
 *   node scripts/acceptance/a3_ux_bug_regression.mjs
 */
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import net from 'node:net'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const projectRoot = path.resolve(path.dirname(__filename), '..', '..')
const frontendDir = path.join(projectRoot, 'frontend')
const pythonExe = path.join(projectRoot, '.venv', 'Scripts', 'python.exe')
const resumePdf = path.join(projectRoot, 'tests', 'fixtures', 'synthetic_resume_a.pdf')

function argValue(name, fallback = '') {
  const index = process.argv.indexOf(name)
  if (index >= 0 && process.argv[index + 1]) return process.argv[index + 1]
  return fallback
}

const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(0, 14)
const runtimeDir = path.resolve(
  argValue('--runtime-dir', process.env.CAREERFLOW_ACCEPTANCE_RUNTIME_DIR || path.join(projectRoot, '.runtime', `a3-ux-regression-${stamp}`)),
)
const screenshotsDir = path.resolve(
  argValue('--screenshots', process.env.CAREERFLOW_ACCEPTANCE_SCREENSHOTS || path.join(runtimeDir, 'screenshots')),
)
fs.mkdirSync(runtimeDir, { recursive: true })
fs.mkdirSync(screenshotsDir, { recursive: true })

const checks = []
const consoleErrors = []
function check(condition, label) {
  if (!condition) throw new Error(`断言失败：${label}`)
  checks.push(label)
  console.log(`PASS ${label}`)
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer()
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      server.close(() => resolve(port))
    })
  })
}

async function waitForHttp(url, child, label, timeoutMs = 60000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (child && child.exitCode !== null) throw new Error(`${label} 提前退出（code=${child.exitCode}）`)
    try {
      const response = await fetch(url)
      if (response.status < 500) return response
    } catch {
      // 等待启动
    }
    await new Promise((resolve) => setTimeout(resolve, 250))
  }
  throw new Error(`等待 ${label} 启动超时：${url}`)
}

function stopChild(child) {
  if (!child || child.exitCode !== null) return
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' })
  } else {
    child.kill('SIGTERM')
  }
}

async function loadPlaywright() {
  const candidates = [
    process.env.PLAYWRIGHT_MODULE_PATH,
    path.join(projectRoot, '.runtime', 'p6c1', 'browser-tools', 'node_modules', 'playwright-core', 'index.js'),
    path.join(frontendDir, 'node_modules', 'playwright-core', 'index.js'),
  ].filter(Boolean)
  const found = candidates.find((candidate) => fs.existsSync(candidate))
  if (!found) throw new Error('未找到 playwright-core；请设置 PLAYWRIGHT_MODULE_PATH')
  const module = await import(pathToFileURL(found).href)
  return module.chromium || module.default?.chromium
}

function browserExecutable() {
  const candidates = [
    process.env.BROWSER_EXECUTABLE_PATH,
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
  ].filter(Boolean)
  const found = candidates.find((candidate) => fs.existsSync(candidate))
  if (!found) throw new Error('未找到可用 Edge/Chrome；请设置 BROWSER_EXECUTABLE_PATH')
  return found
}

function beijingIso(dayOffset, hour, minute = 0) {
  const shifted = new Date(Date.now() + 8 * 3600 * 1000 + dayOffset * 86400 * 1000)
  const y = shifted.getUTCFullYear()
  const m = String(shifted.getUTCMonth() + 1).padStart(2, '0')
  const d = String(shifted.getUTCDate()).padStart(2, '0')
  return `${y}-${m}-${d}T${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}:00+08:00`
}

let apiProcess = null
let viteProcess = null
let browser = null

try {
  const apiPort = await getFreePort()
  const webPort = await getFreePort()
  const apiUrl = `http://127.0.0.1:${apiPort}`
  const webUrl = `http://127.0.0.1:${webPort}`
  console.log(JSON.stringify({ runtimeDir, screenshotsDir, apiUrl, webUrl }))

  apiProcess = spawn(pythonExe, [
    'scripts/acceptance/web_acceptance_server.py',
    '--runtime-dir', runtimeDir,
    '--port', String(apiPort),
    '--backend', 'memory',
  ], { cwd: projectRoot, env: { ...process.env }, stdio: ['ignore', 'pipe', 'pipe'] })
  let apiStderr = ''
  apiProcess.stderr.on('data', (chunk) => { apiStderr += chunk.toString() })
  apiProcess.stdout.on('data', (chunk) => { process.stdout.write(`[api] ${chunk}`) })
  try {
    await waitForHttp(`${apiUrl}/api/applications/workspace`, apiProcess, '隔离后端')
  } catch (error) {
    throw new Error(`${error.message}\n${apiStderr}`)
  }

  const npmCommand = process.platform === 'win32' ? 'npm.cmd' : 'npm'
  viteProcess = spawn(npmCommand, ['run', 'dev', '--', '--port', String(webPort), '--strictPort'], {
    cwd: frontendDir,
    env: {
      ...process.env,
      VITE_API_PROXY_TARGET: apiUrl,
      VITE_ASSISTANT_MODE: 'real',
      VITE_RESUME_MODE: 'real',
      VITE_APPLICATIONS_MODE: 'real',
      VITE_SCHEDULE_MODE: 'real',
      VITE_JOBS_MODE: 'real',
      VITE_REVIEW_MODE: 'real',
      VITE_DASHBOARD_MODE: 'real',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
    shell: process.platform === 'win32',
  })
  let viteStderr = ''
  viteProcess.stderr.on('data', (chunk) => { viteStderr += chunk.toString() })
  try {
    await waitForHttp(`${webUrl}/`, viteProcess, '前端开发服务器')
  } catch (error) {
    throw new Error(`${error.message}\n${viteStderr}`)
  }

  async function api(pathName, init = {}) {
    const headers = { Accept: 'application/json', ...(init.headers || {}) }
    if (init.body) headers['Content-Type'] = 'application/json'
    const response = await fetch(`${apiUrl}${pathName}`, { ...init, headers })
    const text = await response.text()
    if (!response.ok) throw new Error(`${init.method || 'GET'} ${pathName} -> ${response.status} ${text}`)
    return text ? JSON.parse(text) : null
  }

  const chromium = await loadPlaywright()
  browser = await chromium.launch({ executablePath: browserExecutable(), headless: true, args: ['--disable-gpu'] })
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    colorScheme: 'light',
  })
  const page = await context.newPage()
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('pageerror', (error) => consoleErrors.push(error.stack || error.message))

  async function shot(name, target = page) {
    await target.screenshot({ path: path.join(screenshotsDir, name), fullPage: true })
  }
  function nav(label) {
    return page.getByRole('link', { name: label }).first()
  }
  async function goto(pathName) {
    await page.goto(`${webUrl}${pathName}`, { waitUntil: 'networkidle' })
  }

  // =========================================================================
  // 1. 空数据与文案：工作台 / 智能日程 / AI 助手 / 求职复盘
  // =========================================================================
  await goto('/')
  await page.getByText('求职工作台').first().waitFor({ state: 'visible' })
  check((await page.getByRole('button', { name: /处理今日事务/ }).count()) === 0, '工作台无待办时不显示“处理今日事务”按钮')
  check((await page.getByText('今日暂无需要处理的求职事务').count()) > 0, '工作台无待办时展示一致的数据来源说明')
  check((await page.getByText(/真实模式不会回退/).count()) === 0, '工作台不再展示面向开发者的降级说明')
  await shot('01-dashboard-empty.png')

  await goto('/schedule')
  await page.getByTestId('transaction-center').waitFor({ state: 'visible' })
  check(await page.getByTestId('transaction-center-empty').isVisible(), '事务中心无待处理事项时只显示统一空状态')
  check((await page.getByRole('heading', { name: /时间冲突/ }).count()) === 0, '无冲突时不展示冲突区块')
  check((await page.getByRole('heading', { name: /待处理规划任务/ }).count()) === 0, '无规划任务时不展示规划区块')
  check((await page.getByRole('heading', { name: /即将到来的面试和笔试/ }).count()) === 0, '无即将到来面试笔试时不展示对应区块')
  check(await page.getByTestId('course-import-empty-button').isVisible(), '无课程表时保留课程导入入口')
  check((await page.getByTestId('mail-status-panel').innerText()).includes('未配置'), '邮箱未配置状态明确展示')
  await shot('02-schedule-empty.png')

  await goto('/assistant')
  await page.getByRole('heading', { name: 'AI 助手' }).first().waitFor({ state: 'visible' }).catch(() => {})
  await page.waitForFunction(() => !document.body.innerText.includes('正在加载历史会话'))
  check((await page.getByText(/真实模式：回复来自后端真实 Agent/).count()) === 0, 'AI 助手 Real 模式删除开发者技术说明')
  check((await page.getByText(/真实模式/).count()) === 0, 'AI 助手 Real 模式不反复强调真实性')
  check((await page.getByText(/演示模式：所有回复与操作/).count()) === 0, 'Real 模式不显示 Mock 专属提示')
  await shot('03-assistant-empty.png')

  await goto('/review')
  await page.getByTestId('review-scope-note').waitFor({ state: 'visible' })
  check((await page.getByTestId('review-all-scope-note').evaluate((el) => el.tagName.toLowerCase())) === 'details', '复盘统计口径折叠为按需查看详情')
  check((await page.getByTestId('review-all-scope-note').evaluate((el) => el.open)) === false, '复盘统计口径默认折叠')
  check((await page.getByText(/真实模式不会在接口失败时静默回退/).count()) === 0, '复盘不再展示开发者降级说明')
  await shot('04-review-empty.png')

  // =========================================================================
  // 2. Bug4：简历未保存修改保护（真实模式）
  // =========================================================================
  await goto('/resume')
  await page.getByRole('button', { name: '上传第一份简历' }).click()
  const uploadDialog = page.getByRole('dialog').filter({ hasText: '上传简历 PDF' })
  await uploadDialog.locator('input[type=file]').setInputFiles(resumePdf)
  await uploadDialog.getByRole('button', { name: '上传并解析原文' }).click()
  await page.locator('.extract-callout').waitFor({ state: 'visible' })
  await page.getByRole('button', { name: /授权并开始 AI 提取/ }).click()
  const consentDialog = page.getByRole('dialog').filter({ hasText: '授权 AI 信息提取' })
  await consentDialog.waitFor({ state: 'visible' })
  await consentDialog.getByRole('checkbox').check()
  await consentDialog.getByRole('button', { name: '同意并开始提取' }).click()
  await page.locator('.resume-editor').waitFor({ state: 'visible' })

  await page.getByRole('button', { name: '编辑信息' }).click()
  const nameInput = page.locator('.resume-editor input.resume-input').first()
  await nameInput.waitFor({ state: 'visible' })
  await nameInput.fill('林知夏（未保存修改）')
  check(await page.evaluate(() => {
    const event = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(event)
    return event.defaultPrevented
  }), '简历存在未保存修改时 beforeunload 被阻止')

  let failDraftSave = true
  await page.route('**/api/resumes/draft', async (route) => {
    if (route.request().method() === 'PATCH' && failDraftSave) {
      failDraftSave = false
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { code: 'acceptance_save_failure', message: '合成验收：保存草稿临时失败' } }),
      })
      return
    }
    await route.continue()
  })
  await page.getByRole('button', { name: /保存草稿/ }).click()
  await page.getByText(/保存草稿临时失败|保存失败|无法保存/).first().waitFor({ state: 'visible' })
  check((await nameInput.count()) > 0 && (await nameInput.inputValue()) === '林知夏（未保存修改）', '保存失败后保持编辑状态与未保存内容')
  check(await page.evaluate(() => {
    const event = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(event)
    return event.defaultPrevented
  }), '保存失败后仍保持未保存标记')
  await page.unroute('**/api/resumes/draft')

  await nav('求职工作台').click()
  await page.getByRole('dialog').filter({ hasText: '有尚未保存的修改' }).waitFor({ state: 'visible' })
  await page.getByTestId('resume-unsaved-cancel').click()
  check(page.url().endsWith('/resume'), '取消离开时留在简历页')
  check((await nameInput.count()) > 0 && (await nameInput.inputValue()) === '林知夏（未保存修改）', '取消离开时保留编辑内容')

  await nav('求职工作台').click()
  await page.getByTestId('resume-unsaved-confirm').click()
  await page.waitForURL((url) => url.pathname === '/')
  check(new URL(page.url()).pathname === '/', '确认放弃修改后正常离开')

  await goto('/resume')
  await page.locator('.resume-editor').waitFor({ state: 'visible' })
  await page.getByRole('button', { name: '编辑信息' }).click()
  const nameInputAgain = page.locator('.resume-editor input.resume-input').first()
  await nameInputAgain.fill('林知夏（待丢弃）')
  await page.getByRole('button', { name: /版本记录/ }).click()
  await page.getByRole('dialog').filter({ hasText: '有尚未保存的修改' }).waitFor({ state: 'visible' })
  check((await page.getByText(/查看或切换版本记录前需要先确认/).count()) > 0, '未保存修改时查看/切换版本前提醒')
  await page.getByTestId('resume-unsaved-cancel').click()
  check((await nameInputAgain.inputValue()) === '林知夏（待丢弃）', '取消版本记录提醒后保留编辑内容')

  await page.getByRole('button', { name: /上传简历/ }).click()
  await page.getByRole('dialog').filter({ hasText: '有尚未保存的修改' }).waitFor({ state: 'visible' })
  check((await page.getByText(/上传新简历将替换当前草稿/).count()) > 0, '未保存修改时上传新简历前提醒')
  await page.getByTestId('resume-unsaved-cancel').click()
  await page.getByRole('button', { name: '取消' }).click()

  await page.getByRole('button', { name: '编辑信息' }).click()
  const nameInputSave = page.locator('.resume-editor input.resume-input').first()
  await nameInputSave.fill('林知夏（已保存）')
  await page.getByRole('button', { name: /保存草稿/ }).click()
  await page.locator('.resume-editor input.resume-input').first().waitFor({ state: 'detached' })
  check((await page.getByText('林知夏（已保存）').count()) > 0, '保存成功后编辑内容生效并退出编辑')
  check(!(await page.evaluate(() => {
    const event = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(event)
    return event.defaultPrevented
  })), '保存成功后不再触发未保存离开提醒')
  await nav('AI 助手').click()
  await page.waitForURL((url) => url.pathname === '/assistant')
  check((await page.getByRole('dialog').filter({ hasText: '有尚未保存的修改' }).count()) === 0, '保存成功后切换页面不弹多余提醒')

  await goto('/resume')
  await page.locator('.resume-editor').waitFor({ state: 'visible' })
  await page.getByRole('button', { name: /确认并使用/ }).click()
  const confirmDialog = page.getByRole('dialog').filter({ hasText: '确认并使用这份简历' })
  await confirmDialog.getByRole('checkbox').check()
  await confirmDialog.getByRole('button', { name: /确认并生成 V1/ }).click()
  await page.getByRole('region', { name: '简历确认状态' }).getByText(/当前简历已确认/).waitFor({ state: 'visible' })
  check(true, '简历确认流程正常完成（为后续复盘与投递交接提供可信上下文）')

  // =========================================================================
  // 3. 准备合成岗位与投递数据
  // =========================================================================
  async function createTrustedJob({ title, company, description }) {
    const rawText = `岗位名称：${title}\n公司：${company}\n地点：杭州\n岗位描述：${description}\n任职要求：熟悉 Python 与 SQL。`
    const sourceUrl = `https://example.invalid/jobs/${encodeURIComponent(company)}`
    const prepared = await api('/api/jobs/import/draft', {
      method: 'POST',
      body: JSON.stringify({ raw_text: rawText, title, company, origin: '手动导入', source_url: sourceUrl }),
    })
    const draft = {
      title,
      company,
      cities: ['杭州'],
      recruit_types: [],
      recruit_labels: [],
      description,
      requirements: '熟悉 Python 与 SQL。',
      origin: '手动导入',
      source_url: sourceUrl,
    }
    const localDraft = await api('/api/jobs/import/local-draft', {
      method: 'POST',
      body: JSON.stringify({ record_id: prepared.record_id, draft, expected_revision: prepared.revision }),
    })
    const confirmed = await api('/api/jobs/import/confirm', {
      method: 'POST',
      body: JSON.stringify({
        record_id: prepared.record_id,
        draft,
        title,
        company,
        origin: '手动导入',
        source_url: sourceUrl,
        acknowledged: true,
        expected_revision: localDraft.revision,
      }),
    })
    const item = confirmed.confirmed_item
    const identity = `${item.job.source}:${item.job.source_job_id}`
    await api('/api/jobs/favorites', {
      method: 'POST',
      body: JSON.stringify({ job_identity: identity, snapshot_hash: item.snapshot_hash }),
    })
    return { item, identity }
  }

  const jobA = await createTrustedJob({ title: '后端实习生甲', company: '青禾甲科技', description: '合成岗位甲：负责后端接口与数据整理。' })
  const jobB = await createTrustedJob({ title: '数据实习生乙', company: '青禾乙科技', description: '合成岗位乙：负责数据分析与报表。' })
  const appA = await api('/api/applications/from-trusted-job', {
    method: 'POST',
    body: JSON.stringify({ job_identity: jobA.identity, snapshot_hash: jobA.item.snapshot_hash, note: '合成投递甲' }),
  })
  const appB = await api('/api/applications/from-trusted-job', {
    method: 'POST',
    body: JSON.stringify({ job_identity: jobB.identity, snapshot_hash: jobB.item.snapshot_hash, note: '合成投递乙' }),
  })
  try {
    await api(`/api/applications/${appA.application_id}/feedback`, {
      method: 'POST',
      body: JSON.stringify({ content: '合成反馈：技术面沟通清晰，项目描述需要补充量化结果。', source: 'self_review', related_status: appA.status }),
    })
  } catch (error) {
    console.warn(`反馈合成数据写入跳过：${error.message}`)
  }

  // =========================================================================
  // 4. Bug1/3：多个岗位连续分析 + 新建对话不被旧交接拉回
  // =========================================================================
  async function handoffJobFromJobsPage(job) {
    await nav('岗位探索').click()
    await page.waitForURL((url) => url.pathname === '/jobs')
    await page.getByRole('button', { name: /我的收藏/ }).click()
    const card = page.getByRole('button', { name: new RegExp(job.item.job.title) }).first()
    await card.waitFor({ state: 'visible' })
    await card.click()
    await page.getByRole('button', { name: /AI 深度分析/ }).click()
    await page.waitForURL((url) => url.pathname === '/assistant')
    await page.waitForFunction(
      (expected) => document.querySelector('.chat-topbar__title')?.textContent?.trim() === expected,
      `岗位分析 · ${job.item.job.company} · ${job.item.job.title}`.slice(0, 40),
      { timeout: 10000 },
    )
  }

  const expectedJobATitle = `岗位分析 · 青禾甲科技 · 后端实习生甲`
  const expectedJobBTitle = `岗位分析 · 青禾乙科技 · 数据实习生乙`
  await handoffJobFromJobsPage(jobA)
  const titleA = (await page.locator('.chat-topbar__title').innerText()).trim()
  check(titleA === expectedJobATitle, `岗位 A 分析进入其独立目标会话（实际：${titleA}）`)
  check((await page.getByLabel('输入消息').inputValue()).includes('后端实习生甲'), '岗位 A 交接提示词与目标岗位一致')

  const historyCreate = page.locator('.history-column').getByRole('button', { name: '新建对话' })
  await historyCreate.click()
  await page.waitForFunction(() => document.querySelector('.chat-topbar__title')?.textContent?.trim() === '新对话')
  await page.waitForTimeout(600)
  check((await page.locator('.chat-topbar__title').innerText()).trim() === '新对话', '新建对话后不会被旧交接或旧会话自动切回')
  check((await page.getByLabel('输入消息').inputValue()) === '', '新建对话清空交接提示词')

  await handoffJobFromJobsPage(jobB)
  const titleB = (await page.locator('.chat-topbar__title').innerText()).trim()
  check(titleB === expectedJobBTitle, `连续分析岗位 B 时进入新目标会话而非沿用 A（实际：${titleB}）`)
  check((await page.getByLabel('输入消息').inputValue()).includes('数据实习生乙'), '岗位 B 交接提示词为 B 岗位')
  await shot('05-assistant-job-handoff.png')

  await nav('岗位探索').click()
  await page.waitForURL((url) => url.pathname === '/jobs')
  await page.getByRole('button', { name: /我的收藏/ }).click()
  await page.getByRole('button', { name: /后端实习生甲/ }).first().click()
  await page.getByRole('button', { name: /AI 深度分析/ }).click()
  await page.waitForURL((url) => url.pathname === '/assistant')
  await page.waitForFunction(() => !document.body.innerText.includes('正在打开目标会话'))
  check((await page.locator('.chat-topbar__title').innerText()).trim() === expectedJobATitle, '再次分析岗位 A 仍进入 A 的新会话，不串用 B')

  // =========================================================================
  // 5. Bug2：投递交接精确打开绑定会话 + 交替分析 + 失败明确提示
  // =========================================================================
  async function openAppAndHandoff(app, buttonName, expectedTitle) {
    await nav('投递管理').click()
    await page.waitForURL((url) => url.pathname === '/applications')
    const row = page.getByRole('row', { name: new RegExp(`查看 ${app.job.company} ${app.job.title} 的投递详情`) }).first()
    await row.waitFor({ state: 'visible' })
    await row.click()
    const sheet = page.getByRole('dialog').filter({ hasText: '投递详情' })
    await sheet.waitFor({ state: 'visible' })
    const button = sheet.getByRole('button', { name: buttonName })
    await button.waitFor({ state: 'visible' })
    await button.click()
    await page.waitForURL((url) => url.pathname === '/assistant')
    await page.waitForFunction(
      (expected) => {
        const title = document.querySelector('.chat-topbar__title')?.textContent?.trim()
        const text = document.body.innerText
        return !text.includes('正在打开目标会话') && (title === expected || text.includes('无法打开投递绑定的会话'))
      },
      expectedTitle,
      { timeout: 10000 },
    )
  }
  const expectedAppA = '投递分析 · 青禾甲科技 · 后端实习生甲'
  const expectedAppB = '投递材料 · 青禾乙科技 · 数据实习生乙'
  const expectedAppBAnalysis = '投递分析 · 青禾乙科技 · 数据实习生乙'

  await openAppAndHandoff(appA, '分析投递进展', expectedAppA)
  const appTitleA = (await page.locator('.chat-topbar__title').innerText()).trim()
  check(appTitleA === expectedAppA, `投递 A 交接打开其绑定会话（实际：${appTitleA}）`)
  check((await page.getByLabel('输入消息').inputValue()).includes('青禾甲科技'), '投递 A 提示词与绑定投递一致')

  await openAppAndHandoff(appB, '准备材料草稿', expectedAppB)
  const appTitleB = (await page.locator('.chat-topbar__title').innerText()).trim()
  check(appTitleB === expectedAppB, `投递 B 交接打开其绑定会话而非沿用 A（实际：${appTitleB}）`)
  check((await page.getByLabel('输入消息').inputValue()).includes('青禾乙科技'), '投递 B 提示词与绑定投递一致')

  await openAppAndHandoff(appA, '分析投递进展', expectedAppA)
  check((await page.locator('.chat-topbar__title').innerText()).trim() === expectedAppA, '交替再次交接投递 A 仍打开 A 的会话')
  // 重命名投递绑定会话后，重复进入仍按投递 ID 复用该会话（不依赖标题）。
  const sessionsForRename = await api('/api/assistant/sessions')
  const boundA = sessionsForRename.find((item) => item.title === expectedAppA)
  check(Boolean(boundA?.id), '投递 A 的绑定会话可通过服务端标题检索到用于重命名验证')
  const renamed = await api(`/api/assistant/sessions/${boundA.id}`, {
    method: 'PATCH',
    body: JSON.stringify({ title: '用户改名后的投递分析会话' }),
  })
  check(renamed.title === '用户改名后的投递分析会话', '投递 A 绑定会话重命名成功')
  await openAppAndHandoff(appA, '分析投递进展', '用户改名后的投递分析会话')
  check((await page.locator('.chat-topbar__title').innerText()).trim() === '用户改名后的投递分析会话', '重命名后重复进入仍精确复用投递 A 的绑定会话')

  // 模拟目标会话加载失败：必须明确提示，不得静默展示其他会话内容
  let failNextSessionGet = true
  await page.route('**/api/assistant/sessions/*', async (route) => {
    if (route.request().method() === 'GET' && failNextSessionGet) {
      failNextSessionGet = false
      await route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { code: 'assistant_session_not_found', message: '合成验收：目标会话不存在' } }),
      })
      return
    }
    await route.continue()
  })
  await openAppAndHandoff(appB, '分析投递进展', expectedAppBAnalysis)
  await page.getByText(/无法打开投递绑定的会话/).waitFor({ state: 'visible' })
  check((await page.locator('.chat-topbar__title').innerText()).trim() !== expectedAppA && (await page.locator('.chat-topbar__title').innerText()).trim() !== expectedAppB, '目标会话加载失败时不静默切到其他已存在会话')
  check((await page.getByLabel('输入消息').inputValue()).includes('青禾乙科技'), '目标会话失败时仍保留本次交接提示词供用户重试')
  await shot('06-assistant-handoff-failure.png')
  await page.unroute('**/api/assistant/sessions/*')

  // 目标详情失败后，第一次重试列表仍离线。恢复时故意把无关的 A 排在首位。
  const sendButton = page.getByRole('button', { name: '发送消息', exact: true })
  const retryOpen = page.locator('.assistant-banner__action')
  check(await sendButton.isDisabled(), '目标会话打开失败时禁止发送')
  const sessionsUrl = '**/api/assistant/sessions'
  const sessions = await api('/api/assistant/sessions')
  const targetB = sessions.find((item) => item.title === expectedAppBAnalysis)
  check(Boolean(targetB?.id), '服务端存在投递 B 的分析会话')
  let offline = true
  await page.route(sessionsUrl, async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    if (offline) return route.fulfill({ status: 503, json: { detail: { message: '合成验收：列表暂时离线' } } })
    return route.fulfill({ json: [renamed, ...sessions.filter((item) => item.id !== renamed.id)] })
  })
  await retryOpen.click()
  await page.getByText('无法加载会话').waitFor({ state: 'visible' })
  check(await sendButton.isDisabled(), '重试期间列表离线，仍不可把 B 的提示词发给其他会话')
  offline = false
  await retryOpen.click()
  await page.locator('.chat-topbar__title').filter({ hasText: expectedAppBAnalysis }).waitFor({ state: 'visible' })
  check(await sendButton.isEnabled(), '重试恢复后打开目标 B 并允许发送')
  await page.unroute(sessionsUrl)
  // 拦截合成消息，只校验请求目标和正文，不调用模型。
  const messageUrl = '**/api/assistant/sessions/*/messages'
  await page.route(messageUrl, (route) => route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' }))
  const [sent] = await Promise.all([page.waitForRequest(messageUrl), sendButton.click()])
  check(new URL(sent.url()).pathname === `/api/assistant/sessions/${targetB.id}/messages`
    && sent.postDataJSON().prompt.includes('青禾乙科技'), '恢复后 B 的提示词只发往 B 的会话 ID')
  await page.unroute(messageUrl)

  // =========================================================================
  // 6. Bug5：日程删除版本冲突（409）与前端提示/重载/再删除
  // =========================================================================
  const tomorrowStart = beijingIso(1, 10)
  const tomorrowEnd = beijingIso(1, 11)
  const targetItem = (await api('/api/schedule/items', {
    method: 'POST',
    body: JSON.stringify({ title: '合成面试待删除', kind: 'interview', start: tomorrowStart, end: tomorrowEnd, location: '线上' }),
  })).item
  await api('/api/schedule/items', {
    method: 'POST',
    body: JSON.stringify({ title: '合成冲突个人日程', kind: 'personal', start: tomorrowStart, end: tomorrowEnd }),
  })

  await nav('智能日程').click()
  await page.waitForURL((url) => url.pathname === '/schedule')
  await page.getByTestId('transaction-center').waitFor({ state: 'visible' })
  await page.getByRole('heading', { name: /时间冲突/ }).waitFor({ state: 'visible' })
  check((await page.getByTestId('conflict-card-0').count()) > 0, '存在时间冲突时展示冲突提醒')
  check((await page.getByRole('heading', { name: /即将到来的面试和笔试/ }).isVisible()), '存在即将到来的面试时展示对应提醒')
  await shot('07-schedule-populated.png')

  const targetRow = page.locator('.upcoming-row').filter({ hasText: '合成面试待删除' }).first()
  await targetRow.waitFor({ state: 'visible' })
  await targetRow.click()
  const detailDialog = page.getByTestId('schedule-item-detail-dialog')
  await detailDialog.waitFor({ state: 'visible' })
  await page.getByTestId('schedule-item-delete').click()
  await page.getByTestId('schedule-item-delete-panel').waitFor({ state: 'visible' })

  const patched = (await api(`/api/schedule/items/${targetItem.item_id}`, {
    method: 'PATCH',
    body: JSON.stringify({ title: '其他标签页修改后的合成面试', expected_updated_at: targetItem.updated_at }),
  })).item
  check(patched.updated_at !== targetItem.updated_at, '其他标签页更新后日程版本已变化')

  await page.getByTestId('schedule-item-delete-confirm').click()
  await detailDialog.getByText(/数据已变化/).waitFor({ state: 'visible' })
  await page.waitForFunction(() => document.querySelector('[data-testid="schedule-item-detail-title"]')?.textContent === '其他标签页修改后的合成面试')
  check(true, '旧版本删除返回 409 后提示数据已变化并刷新为最新日程')
  const stillThere = await api('/api/schedule/workspace')
  check(stillThere.items.some((item) => item.item_id === targetItem.item_id), '版本冲突的删除请求未删除其他标签页刚修改的日程')
  await shot('08-schedule-delete-conflict.png')

  await page.getByTestId('schedule-item-delete-confirm').click()
  await detailDialog.waitFor({ state: 'hidden' })
  const afterDelete = await api('/api/schedule/workspace')
  check(!afterDelete.items.some((item) => item.item_id === targetItem.item_id), '用户核对最新数据后再次确认删除成功')
  check(true, 'Bug5 日程删除版本校验与前端交互验证完成')

  // =========================================================================
  // 7. 有数据页面截图与关键断言（工作台 / 复盘）
  // =========================================================================
  await goto('/')
  const overview = await api('/api/dashboard/overview')
  const pendingCount = overview.pending?.available ? overview.pending.items.length : null
  if (pendingCount && pendingCount > 0) {
    check(await page.getByRole('button', { name: /处理今日事务/ }).isVisible(), '工作台有待办时显示“处理今日事务”按钮')
    check((await page.getByText(new RegExp(`当前有\\s*${pendingCount}\\s*项`)).count()) > 0, '工作台按钮显隐与展示数量使用同一待办数据源')
  } else {
    check((await page.getByRole('button', { name: /处理今日事务/ }).count()) === 0, '工作台无待办时继续保持隐藏')
  }
  // 用受控响应验证“有待办”布局：只改写 overview.pending，不点击事务弹窗。
  await page.route('**/api/dashboard/overview*', async (route) => {
    const response = await route.fetch()
    const payload = await response.json()
    payload.pending = {
      ...payload.pending,
      available: true,
      items: [{ id: 'synthetic-pending-1' }, { id: 'synthetic-pending-2' }],
    }
    await route.fulfill({ response, body: JSON.stringify(payload), headers: { ...response.headers(), 'content-type': 'application/json' } })
  })
  await goto('/')
  await page.getByRole('button', { name: /处理今日事务/ }).waitFor({ state: 'visible' })
  check((await page.getByText(/当前有\s*2\s*项/).count()) > 0, '工作台有待办时按钮显隐与展示数量使用同一待办数据源')
  check(await page.getByRole('link', { name: '探索岗位' }).isVisible(), '有待办时其他按钮保持可见且布局自然')
  await shot('09-dashboard-populated.png')
  await page.unroute('**/api/dashboard/overview*')

  await goto('/review')
  await page.getByTestId('review-scope-note').waitFor({ state: 'visible' })
  await page.getByText(/青禾甲科技/).first().waitFor({ state: 'visible' })
  await page.getByTestId('review-all-scope-note').locator('summary').click()
  check(await page.getByTestId('review-all-scope-note').evaluate((el) => el.open), '复盘统计口径可展开查看详细说明')
  await shot('10-review-populated.png')

  // =========================================================================
  // 8. 异常状态：四个页面接口失败时明确提示且不伪造数据
  // =========================================================================
  await page.route('**/api/dashboard/overview*', (route) => route.fulfill({
    status: 503,
    contentType: 'application/json',
    body: JSON.stringify({ detail: { code: 'acceptance_dashboard_failure', message: '合成验收：工作台接口暂时不可用' } }),
  }))
  await goto('/')
  await page.getByText(/暂时无法加载工作台数据/).waitFor({ state: 'visible' })
  check((await page.getByText(/合成验收|暂时不可用|失败/).count()) > 0, '工作台异常状态明确提示')
  await shot('11-dashboard-error.png')
  await page.unroute('**/api/dashboard/overview*')

  await page.route('**/api/schedule/workspace*', (route) => route.fulfill({
    status: 503,
    contentType: 'application/json',
    body: JSON.stringify({ detail: { code: 'acceptance_schedule_failure', message: '合成验收：日程接口暂时不可用' } }),
  }))
  await goto('/schedule')
  await page.getByText(/日程接口暂时不可用|无法读取|失败/).first().waitFor({ state: 'visible' })
  check((await page.getByText(/真实模式不会.*Mock/).count()) === 0, '日程异常状态不展示已删除的开发者降级说明')
  await shot('12-schedule-error.png')
  await page.unroute('**/api/schedule/workspace*')

  await page.route('**/api/review/overview*', (route) => route.fulfill({
    status: 503,
    contentType: 'application/json',
    body: JSON.stringify({ detail: { code: 'acceptance_review_failure', message: '合成验收：复盘接口暂时不可用' } }),
  }))
  await goto('/review')
  await page.getByTestId('review-overview-error').waitFor({ state: 'visible' })
  check((await page.getByText(/复盘接口暂时不可用|失败/).count()) > 0, '复盘异常状态明确提示')
  await shot('13-review-error.png')
  await page.unroute('**/api/review/overview*')

  await page.route('**/api/assistant/sessions', (route) => route.fulfill({
    status: 503,
    contentType: 'application/json',
    body: JSON.stringify({ detail: { code: 'acceptance_assistant_failure', message: '合成验收：助手服务暂时不可用' } }),
  }))
  await goto('/assistant')
  await page.getByText('无法加载会话').waitFor({ state: 'visible' })
  check((await page.getByText(/暂时不可用|失败/).count()) > 0, 'AI 助手异常状态明确提示')
  await shot('14-assistant-error.png')
  await page.unroute('**/api/assistant/sessions')

  const report = {
    ok: true,
    checks,
    consoleErrors,
    screenshotsDir,
    summary: { passed: checks.length, consoleErrors: consoleErrors.length },
  }
  fs.writeFileSync(path.join(screenshotsDir, 'ux-regression-report.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify(report.summary))
} catch (error) {
  const report = {
    ok: false,
    error: error.stack || String(error),
    checks,
    consoleErrors,
    screenshotsDir,
  }
  try {
    fs.writeFileSync(path.join(screenshotsDir, 'ux-regression-report.json'), JSON.stringify(report, null, 2))
  } catch {
    // 忽略报告写入失败
  }
  console.error(error)
  process.exitCode = 1
} finally {
  if (browser) await browser.close().catch(() => {})
  stopChild(viteProcess)
  stopChild(apiProcess)
}
