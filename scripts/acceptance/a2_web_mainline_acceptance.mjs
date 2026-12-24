/**
 * A2 Web 投递主线可重复验收脚本（供后续阶段回归复用）。
 *
 * 能力：
 * - 自动启动隔离后端（scripts/acceptance/web_acceptance_server.py）与 Vite 真实模式前端；
 * - 从空业务库经 Web UI 完成：缺少可信简历引导 → 简历人工确认 → 手动导入可信岗位 →
 *   投递草稿 → 真实接口失败分支 → 材料授权生成 → 编辑重新核验 → 双窗口 409 保留文本 →
 *   未解决断言分支 → 人工确认 → 显式选材 → 审批拒绝无回执 → 批准一次 simulated 回执；
 * - 外部模型、岗位源、邮箱均为受控本机替身，不调用付费模型或真实外部服务。
 *
 * 用法（示例）：
 *   node scripts/acceptance/a2_web_mainline_acceptance.mjs --backend memory
 *   CAREERFLOW_MYSQL_USER=root CAREERFLOW_MYSQL_PASSWORD=... \
 *     CAREERFLOW_MYSQL_DATABASE=careerflow_a2_web_test \
 *     node scripts/acceptance/a2_web_mainline_acceptance.mjs --backend mysql --reset-mysql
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

function argValue(name, fallback = '') {
  const index = process.argv.indexOf(name)
  if (index >= 0 && process.argv[index + 1]) return process.argv[index + 1]
  return fallback
}
function hasFlag(name) {
  return process.argv.includes(name)
}

const backend = argValue('--backend', process.env.CAREERFLOW_ACCEPTANCE_BACKEND || 'memory')
const resetMysql = hasFlag('--reset-mysql')
const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(0, 14)
const runtimeDir = path.resolve(
  argValue('--runtime-dir', process.env.CAREERFLOW_ACCEPTANCE_RUNTIME_DIR || path.join(projectRoot, '.runtime', `a2-web-acceptance-${stamp}`)),
)
const screenshotsDir = path.resolve(
  argValue('--screenshots', process.env.CAREERFLOW_ACCEPTANCE_SCREENSHOTS || path.join(runtimeDir, 'screenshots')),
)
const resumePdf = path.join(projectRoot, 'tests', 'fixtures', 'synthetic_resume_a.pdf')
const reportPath = path.join(screenshotsDir, 'acceptance-report.json')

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
    if (child && child.exitCode !== null) {
      throw new Error(`${label} 提前退出（code=${child.exitCode}）`)
    }
    try {
      const response = await fetch(url)
      if (response.status < 500) return response
    } catch {
      // 继续等待启动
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
  if (!found) {
    throw new Error('未找到 playwright-core；请设置 PLAYWRIGHT_MODULE_PATH 指向已安装的 playwright-core/index.js')
  }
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

let apiProcess = null
let viteProcess = null
let browser = null
let failure = null

try {
  const apiPort = await getFreePort()
  const webPort = await getFreePort()
  const apiUrl = `http://127.0.0.1:${apiPort}`
  const webUrl = `http://127.0.0.1:${webPort}`
  console.log(JSON.stringify({ runtimeDir, screenshotsDir, backend, apiUrl, webUrl, resetMysql }))

  const serverArgs = [
    'scripts/acceptance/web_acceptance_server.py',
    '--runtime-dir', runtimeDir,
    '--port', String(apiPort),
    '--backend', backend,
  ]
  if (backend === 'mysql' && resetMysql) serverArgs.push('--reset-mysql')
  apiProcess = spawn(pythonExe, serverArgs, {
    cwd: projectRoot,
    env: { ...process.env },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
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
      VITE_APPLICATIONS_MODE: 'real',
      VITE_RESUME_MODE: 'real',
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

  const chromium = await loadPlaywright()
  browser = await chromium.launch({
    executablePath: browserExecutable(),
    headless: true,
    args: ['--disable-gpu'],
  })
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

  async function shot(targetPage, name) {
    await targetPage.screenshot({ path: path.join(screenshotsDir, name), fullPage: true })
  }

  async function selectOption(targetPage, triggerLabel, optionText) {
    await targetPage.getByRole('combobox', { name: triggerLabel }).click()
    await targetPage.getByRole('option').filter({ hasText: optionText }).first().click()
  }

  async function createApplicationViaWizard({ title, company, sourceUrl, rawText, description, requirements }) {
    await page.goto(`${webUrl}/applications`, { waitUntil: 'networkidle' })
    await page.getByRole('button', { name: /新建投递/ }).first().click()
    const wizard = page.getByRole('dialog').filter({ hasText: '新建投递' })
    await wizard.waitFor({ state: 'visible' })
    await wizard.getByRole('button', { name: '手动添加其他渠道岗位' }).click()
    const importDialog = page.getByRole('dialog').filter({ hasText: '手动导入招聘信息' })
    await importDialog.waitFor({ state: 'visible' })
    await importDialog.getByPlaceholder('选填，例如：Java 后端实习生').fill(title)
    await importDialog.getByPlaceholder('选填，例如：星河科技').fill(company)
    await importDialog.getByPlaceholder('选填，例如：官网').fill('合成验收官网')
    await importDialog.getByPlaceholder('选填，https://...').fill(sourceUrl)
    await importDialog.locator('textarea').first().fill(rawText)
    await importDialog.getByRole('button', { name: /下一步：核验草稿/ }).click()
    await importDialog.getByRole('button', { name: '人工填写草稿' }).waitFor({ state: 'visible' })
    await importDialog.getByRole('button', { name: '人工填写草稿' }).click()
    await importDialog.getByPlaceholder('杭州、上海').fill('杭州')
    const textareas = importDialog.locator('textarea')
    await textareas.nth(0).fill(description)
    await textareas.nth(1).fill(requirements)
    await importDialog.getByText('我已人工核验 JD 原文、字段与提示').click()
    await importDialog.getByRole('button', { name: '确认导入' }).click()
    await importDialog.waitFor({ state: 'hidden' })
    await wizard.getByText('已确认导入').waitFor({ state: 'visible' })
    await wizard.getByRole('button', { name: /下一步 · 准备信息/ }).click()
    await wizard.getByRole('button', { name: /下一步 · 确认创建/ }).waitFor({ state: 'visible' })
    await wizard.getByRole('button', { name: /下一步 · 确认创建/ }).click()
    await wizard.getByRole('button', { name: '确认创建投递' }).click()
    await wizard.waitFor({ state: 'hidden' })
    await page.getByRole('row', { name: new RegExp(`查看 ${company} ${title} 的投递详情`) }).first().waitFor({ state: 'visible' })
  }

  async function openDetail(expectedCompany) {
    await page.getByRole('row', { name: new RegExp(`查看 ${expectedCompany}.*的投递详情`) }).first().click()
    const sheet = page.getByRole('dialog').filter({ hasText: '投递详情' })
    await sheet.waitFor({ state: 'visible' })
    const workspace = sheet.getByRole('region', { name: '投递材料工作区' })
    await workspace.waitFor({ state: 'visible' })
    return { sheet, workspace }
  }

  // ---------------------------------------------------------------------------
  // 0. 缺少可信已确认简历时的明确引导（空业务库 + 可信岗位草稿）
  // ---------------------------------------------------------------------------
  await createApplicationViaWizard({
    title: '前端平台实习生（引导分支）',
    company: '青禾引导合成科技',
    sourceUrl: 'https://example.invalid/jobs/a2-guidance',
    rawText: '岗位名称：前端平台实习生（引导分支）\n公司：青禾引导合成科技\n地点：杭州\n岗位描述：用于验证缺少已确认简历时的材料上下文引导。\n任职要求：了解 Python 或前端基础。',
    description: '合成引导岗位描述：验证缺少可信材料上下文时的提示与恢复入口。',
    requirements: '合成要求：不调用外部模型或真实招聘平台。',
  })
  let { sheet, workspace } = await openDetail('青禾引导合成科技')
  await workspace.getByText('缺少可信材料上下文，暂时不能生成材料').waitFor({ state: 'visible' })
  check(await workspace.getByText(/尚未确认生效简历/).isVisible(), '缺少已确认简历时显示恢复引导')
  check(await workspace.getByRole('link', { name: '前往我的简历' }).isVisible(), '缺少已确认简历时提供“前往我的简历”入口')
  check(await workspace.getByRole('button', { name: /生成材料草稿/ }).isDisabled(), '缺少可信上下文时禁止生成材料')
  check(await workspace.getByRole('checkbox').first().isDisabled(), '缺少可信上下文时禁止勾选模型授权')
  check((await sheet.getByText(/尚无该投递下已确认的材料快照/).count()) > 0, '缺少已确认材料时审批区给出引导且不显示发起按钮')
  await shot(page, '01-context-missing-guidance.png')
  await sheet.getByRole('button', { name: '关闭投递详情' }).click()
  await sheet.waitFor({ state: 'hidden' })

  // ---------------------------------------------------------------------------
  // 1. 我的简历：上传 → 显式授权提取（本地替身）→ 人工确认 V1
  // ---------------------------------------------------------------------------
  await page.goto(`${webUrl}/resume`, { waitUntil: 'networkidle' })
  await page.getByRole('button', { name: '上传第一份简历' }).click()
  const uploadDialog = page.getByRole('dialog').filter({ hasText: '上传简历 PDF' })
  await uploadDialog.locator('input[type=file]').setInputFiles(resumePdf)
  await uploadDialog.getByRole('button', { name: '上传并解析原文' }).click()
  await page.locator('.extract-callout').waitFor({ state: 'visible' })
  await page.getByRole('button', { name: /授权并开始 AI 提取/ }).click()
  const consentDialog = page.getByRole('dialog').filter({ hasText: '授权 AI 信息提取' })
  await consentDialog.waitFor({ state: 'visible' })
  const extractConsentButton = consentDialog.getByRole('button', { name: '同意并开始提取' })
  check(await extractConsentButton.isDisabled(), '简历提取前必须显式勾选授权')
  await consentDialog.getByRole('checkbox').check()
  await extractConsentButton.click()
  await page.locator('.resume-editor').waitFor({ state: 'visible' })
  await shot(page, '02-resume-extracted.png')
  await page.getByRole('button', { name: /确认并使用/ }).click()
  const confirmDialog = page.getByRole('dialog').filter({ hasText: '确认并使用这份简历' })
  await confirmDialog.waitFor({ state: 'visible' })
  const confirmButton = confirmDialog.getByRole('button', { name: /确认并生成 V1/ })
  check(await confirmButton.isDisabled(), '简历确认前必须显式勾选人工确认')
  await confirmDialog.getByRole('checkbox').check()
  await confirmButton.click()
  await page.getByRole('region', { name: '简历确认状态' }).getByText(/当前简历已确认/).waitFor({ state: 'visible' })
  await shot(page, '03-resume-confirmed.png')

  // ---------------------------------------------------------------------------
  // 2. 投递管理：可信岗位手动导入 → 投递草稿（空业务库中仅保留这两条合成记录）
  // ---------------------------------------------------------------------------
  await createApplicationViaWizard({
    title: 'AI 应用开发实习生（A2 主线）',
    company: '青禾验收合成科技',
    sourceUrl: 'https://example.invalid/jobs/a2-mainline',
    rawText: '岗位名称：AI 应用开发实习生（A2 主线）\n公司：青禾验收合成科技\n地点：杭州\n岗位描述：参与求职材料生成、事实核验与本地模拟投递流程。\n任职要求：熟悉 Python 与 SQL，能够清晰沟通。',
    description: '合成主线岗位描述：用于验证 Web 材料生成、编辑核验、人工确认与模拟投递审批闭环。',
    requirements: '合成要求：熟悉 Python 与 SQL；本岗位为本地合成数据，不指向真实招聘。',
  })
  ;({ sheet, workspace } = await openDetail('青禾验收合成科技'))
  await workspace.getByText(/可信上下文已就绪/).waitFor({ state: 'visible' })
  check(await workspace.getByText(/尚未关联材料/).isVisible(), '新投递默认没有预置材料')
  check((await workspace.locator('article.material-card').count()) === 0, '新投递没有预置已确认材料')
  await shot(page, '04-detail-empty-material-workspace.png')

  async function fetchDetailForCompany(company) {
    const wsResponse = await fetch(`${apiUrl}/api/applications/workspace`)
    const wsBody = await wsResponse.json()
    const item = wsBody.items.find((row) => row.application.job.company === company)
    if (!item) throw new Error(`找不到 ${company} 的投递记录`)
    const detailRes = await fetch(`${apiUrl}/api/applications/${item.application.application_id}/detail`)
    return { item, detail: await detailRes.json() }
  }

  let failNextDetailGetForA = false
  await page.route('**/api/applications/*/detail', async (route) => {
    if (failNextDetailGetForA) {
      failNextDetailGetForA = false
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { code: 'acceptance_refresh_failure', message: '合成验收：刷新投递详情临时失败' } }),
      })
      return
    }
    await route.continue()
  })

  // ---------------------------------------------------------------------------
  // 3. 真实接口失败分支：面试准备材料由本机替身模拟外部模型故障
  // ---------------------------------------------------------------------------
  await selectOption(page, '选择要生成的材料类型', '面试准备建议')
  const consentLabel = workspace.locator('label').filter({ hasText: '我已知悉并同意' })
  await consentLabel.locator('input[type=checkbox]').check()
  const generateButton = workspace.getByRole('button', { name: /生成材料草稿/ })
  check(await generateButton.isEnabled(), '可信上下文就绪并显式授权后可生成材料')
  await generateButton.click()
  await sheet.getByText(/生成材料失败/).waitFor({ state: 'visible' })
  check(await workspace.getByText(/尚未关联材料/).isVisible(), '真实接口失败时不产生材料记录、不展示 Mock 数据')
  check((await sheet.getByText(/已生成材料草稿/).count()) === 0, '真实接口失败时不显示成功提示')
  await shot(page, '05-real-api-failure.png')

  // ---------------------------------------------------------------------------
  // 4. 正常授权生成求职信草稿：写入成功但详情刷新失败时禁止重复生成
  // ---------------------------------------------------------------------------
  await selectOption(page, '选择要生成的材料类型', '求职信')
  if (!(await consentLabel.locator('input[type=checkbox]').isChecked())) {
    await consentLabel.locator('input[type=checkbox]').check()
  }
  check(await consentLabel.locator('input[type=checkbox]').isChecked(), '生成前保持显式授权勾选')
  failNextDetailGetForA = true
  await generateButton.click()
  await sheet.getByText(/材料草稿已生成，但刷新投递详情失败/).waitFor({ state: 'visible' })
  check(await workspace.getByText('投递详情已过期，材料与审批操作已暂停').isVisible(), '写入成功但刷新失败时明确标记详情过期')
  check(await generateButton.isDisabled(), '详情过期时禁止继续生成以避免重复')
  check((await workspace.locator('article.material-card').count()) === 0, '刷新失败时不基于旧详情伪造材料展示')
  check((await sheet.getByText(/已生成材料草稿；请核对/).count()) === 0, '刷新失败时不显示完整成功提示')
  const afterGenerateRefreshFailure = await fetchDetailForCompany('青禾验收合成科技')
  check(afterGenerateRefreshFailure.detail.materials.length === 1, '后端只生成一份草稿且未重复')
  await shot(page, '06-generate-write-refresh-failed.png')
  await workspace.getByRole('button', { name: /重新加载投递详情/ }).click()
  const materialCard = workspace.locator('article.material-card').filter({ hasText: '求职信' }).first()
  await materialCard.waitFor({ state: 'visible' })
  check((await workspace.getByText('投递详情已过期，材料与审批操作已暂停').count()) === 0, '重新加载成功后清除详情过期状态')
  check((await sheet.locator('article.material-card').count()) === 1, '生成只新增一份材料草稿')
  check((await materialCard.getByText(/当前事实依据/).count()) > 0, '生成结果展示事实依据与版本')
  check((await materialCard.getByText(/我是林知夏/).count()) > 0, '事实依据展示简历原文断言')
  const editor = materialCard.locator('textarea')
  const initialContent = await editor.inputValue()
  check(initialContent.includes('林知夏'), '生成草稿正文来自服务端可信上下文')
  await shot(page, '07-material-generated-reloaded.png')

  // ---------------------------------------------------------------------------
  // 5. 双窗口 409：保留冲突文本，重载成功/失败及手动恢复
  // ---------------------------------------------------------------------------
  const pageB = await context.newPage()
  pageB.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(`[pageB] ${message.text()}`)
  })
  pageB.on('pageerror', (error) => consoleErrors.push(`[pageB] ${error.stack || error.message}`))
  await pageB.goto(`${webUrl}/applications`, { waitUntil: 'networkidle' })
  await pageB.getByRole('row', { name: /查看 青禾验收合成科技.*的投递详情/ }).first().click()
  const sheetB = pageB.getByRole('dialog').filter({ hasText: '投递详情' })
  const workspaceB = sheetB.getByRole('region', { name: '投递材料工作区' })
  const materialCardB = workspaceB.locator('article.material-card').filter({ hasText: '求职信' }).first()
  await materialCardB.locator('textarea').waitFor({ state: 'visible' })
  const editorB = materialCardB.locator('textarea')

  const pageAContent = '您好，我是林知夏。\n我掌握 Python。\n感谢您阅读这份合成求职信，期待进一步沟通。'
  await editor.fill(pageAContent)
  await materialCard.getByRole('button', { name: '保存修改并重新核验' }).click()
  await sheet.getByText(/已保存修改并重新核验/).waitFor({ state: 'visible' })
  await page.waitForFunction(
    (expected) => {
      const card = document.querySelector('article.material-card')
      const textarea = card?.querySelector('textarea')
      return textarea && textarea.value === expected && !document.body.innerText.includes('检测到材料版本或确认状态冲突')
    },
    pageAContent,
  )
  check((await materialCard.getByText(/材料版本 v1/).count()) > 0, '保存修改递增版本并重新核验')
  check((await materialCard.locator('textarea').inputValue()) === pageAContent, '新窗口内容已持久化')
  await shot(page, '08-material-edited-revalidated.png')

  let failNextDetailGetForB = false
  await pageB.route('**/api/applications/*/detail', async (route) => {
    if (failNextDetailGetForB) {
      failNextDetailGetForB = false
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { code: 'acceptance_refresh_failure_b', message: '合成验收：旧窗口刷新详情临时失败' } }),
      })
      return
    }
    await route.continue()
  })

  const pageBContent = '页面 B 尚未保存的正文。\n我精通量子计算。'
  await editorB.fill(pageBContent)
  await materialCardB.getByRole('button', { name: '保存修改并重新核验' }).click()
  await workspaceB.getByText('检测到材料版本或确认状态冲突').waitFor({ state: 'visible' })
  check((await editorB.inputValue()) === pageBContent, '409 冲突后保留旧窗口未保存文本')
  check((await sheetB.getByText(/材料版本或确认状态已变化/).count()) > 0, '409 冲突展示版本/确认状态变化原因')
  check((await workspaceB.getByRole('button', { name: /重新加载投递详情/ }).isVisible()), '409 冲突提供重新加载引导')
  check((await sheetB.getByText(/已保存修改并重新核验/).count()) === 0, '409 冲突不显示保存成功')
  const generateSelectB = workspaceB.getByRole('combobox', { name: '选择要生成的材料类型' })
  const consentB = workspaceB.locator('label').filter({ hasText: '我已知悉并同意' }).locator('input[type=checkbox]')
  const generateButtonB = workspaceB.getByRole('button', { name: /生成材料草稿/ })
  const saveButtonB = materialCardB.getByRole('button', { name: '保存修改并重新核验' })
  const confirmAckB = materialCardB.locator('label').filter({ hasText: '我已逐项核对正文与事实依据' }).locator('input[type=checkbox]')
  const confirmButtonB = materialCardB.getByRole('button', { name: '人工确认并生成快照' })
  const transitionButtonB = () => sheetB.getByRole('button', { name: '撤回 / 取消投递' })
  const assertConflictBlockedB = async (phase) => {
    check(await generateSelectB.isDisabled(), `409 ${phase}禁止继续选择生成材料类型`)
    check(await consentB.isDisabled(), `409 ${phase}禁止勾选模型授权`)
    check(await generateButtonB.isDisabled(), `409 ${phase}禁止继续生成材料`)
    check(await editorB.isDisabled(), `409 ${phase}禁止继续编辑材料正文`)
    check(await saveButtonB.isDisabled(), `409 ${phase}禁止继续保存材料`)
    check(await confirmAckB.isDisabled(), `409 ${phase}禁止勾选人工确认`)
    check(await confirmButtonB.isDisabled(), `409 ${phase}禁止人工确认`)
    check(await transitionButtonB().isDisabled(), `409 ${phase}禁止状态推进`)
    check(await sheetB.getByText('投递详情已过期，审批选择与处理已暂停').isVisible(), `409 ${phase}暂停审批操作`)
  }
  await assertConflictBlockedB('尚未重载前')
  const conflictPanelB = materialCardB.locator('[aria-label="冲突文本保留区"]')
  await conflictPanelB.waitFor({ state: 'visible' })
  await conflictPanelB.locator('summary').click()
  check((await conflictPanelB.textContent()).includes(pageBContent), '409 独立保留冲突文本供核对')
  await shot(pageB, '09-material-conflict-preserved.png')

  failNextDetailGetForB = true
  await workspaceB.getByRole('button', { name: /重新加载投递详情/ }).first().click()
  await workspaceB.getByText(/重新加载投递详情失败/).waitFor({ state: 'visible' })
  check((await editorB.inputValue()) === pageBContent, '409 后重新加载失败仍保留未保存文本')
  check((await materialCardB.locator('[aria-label="冲突文本保留区"]').count()) === 1, '重新加载失败仍保留独立冲突文本区')
  check(await materialCardB.getByRole('button', { name: '恢复冲突文本到编辑框' }).isDisabled(), '重载失败前禁止直接恢复覆盖')
  await assertConflictBlockedB('重载失败后仍')
  await shot(pageB, '10-conflict-reload-failed-preserved.png')

  await workspaceB.getByRole('button', { name: /重新加载投递详情/ }).first().click()
  await pageB.waitForFunction(
    (expected) => {
      const card = document.querySelector('article.material-card')
      const textarea = card?.querySelector('textarea')
      return textarea && textarea.value === expected
        && !document.body.innerText.includes('检测到材料版本或确认状态冲突')
        && !document.body.innerText.includes('重新加载投递详情失败')
    },
    pageAContent,
  )
  check((await editorB.inputValue()) === pageAContent, '显式重新加载成功后展示服务端最新正文')
  const reloadedPanelB = materialCardB.locator('[aria-label="冲突文本保留区"]')
  check((await reloadedPanelB.textContent()).includes(pageBContent), '重新加载成功后仍独立保留冲突文本')
  const backendAfterConflictReload = await fetchDetailForCompany('青禾验收合成科技')
  check(backendAfterConflictReload.detail.materials[0].draft.content === pageAContent, '重新加载不会自动覆盖服务端新版本')
  check(await generateSelectB.isEnabled(), '409 重载成功后恢复生成材料选择')
  check(await consentB.isEnabled(), '409 重载成功后恢复模型授权勾选')
  check(!(await editorB.isDisabled()), '409 重载成功后恢复编辑材料正文')
  check(await confirmAckB.isEnabled(), '409 重载成功后恢复人工确认勾选')
  check(await transitionButtonB().isEnabled(), '409 重载成功后恢复状态推进')
  check((await sheetB.getByText('投递详情已过期，审批选择与处理已暂停').count()) === 0, '409 重载成功后解除审批暂停提示')
  await shot(pageB, '11-conflict-reloaded-preserved-draft.png')

  await materialCardB.getByRole('button', { name: '恢复冲突文本到编辑框' }).click()
  check((await editorB.inputValue()) === pageBContent, '可手动将冲突文本恢复到编辑框')
  check(await materialCardB.getByRole('button', { name: '人工确认并生成快照' }).isDisabled(), '手动恢复未保存文本时禁止人工确认')
  const backendAfterConflictRestore = await fetchDetailForCompany('青禾验收合成科技')
  check(backendAfterConflictRestore.detail.materials[0].draft.content === pageAContent, '手动恢复只进入编辑框，不自动写回服务端')
  await shot(pageB, '12-conflict-restored-manual-unsaved.png')
  await editorB.fill(pageAContent)
  await pageB.waitForTimeout(100)
  await materialCardB.getByRole('button', { name: '丢弃保留的冲突文本' }).click()
  check((await materialCardB.locator('[aria-label="冲突文本保留区"]').count()) === 0, '可手动丢弃核对完的冲突文本')
  await pageB.close()

  // ---------------------------------------------------------------------------
  // 6. 写入成功但详情刷新失败（编辑路径）：阻止继续确认并恢复最新详情
  // ---------------------------------------------------------------------------
  const editRefreshContent = '您好，我是林知夏。\n我掌握 Python。\n感谢您阅读这份合成求职信，这是刷新失败测试后的正文。'
  failNextDetailGetForA = true
  await editor.fill(editRefreshContent)
  await materialCard.getByRole('button', { name: '保存修改并重新核验' }).click()
  await sheet.getByText(/材料修改已保存并重新核验，但刷新投递详情失败/).waitFor({ state: 'visible' })
  check(await workspace.getByText('投递详情已过期，材料与审批操作已暂停').isVisible(), '编辑写入成功但刷新失败时明确标记详情过期')
  check((await sheet.getByText(/已保存修改并重新核验事实依据/).count()) === 0, '编辑刷新失败时不显示完整成功提示')
  check(await materialCard.getByRole('button', { name: '保存修改并重新核验' }).isDisabled(), '详情过期时禁止继续保存或确认')
  const backendAfterEditRefreshFailure = await fetchDetailForCompany('青禾验收合成科技')
  check(
    backendAfterEditRefreshFailure.detail.materials[0].revision === 2
      && backendAfterEditRefreshFailure.detail.materials[0].draft.content === editRefreshContent,
    '编辑刷新失败时后端已实际保存修改',
  )
  await shot(page, '13-edit-write-refresh-failed.png')
  await workspace.getByRole('button', { name: /重新加载投递详情/ }).click()
  await page.waitForFunction(
    (expected) => {
      const card = document.querySelector('article.material-card')
      const textarea = card?.querySelector('textarea')
      return textarea && textarea.value === expected
        && !document.body.innerText.includes('投递详情已过期，材料与审批操作已暂停')
    },
    editRefreshContent,
  )
  check((await materialCard.locator('textarea').inputValue()) === editRefreshContent, '编辑刷新失败后重载成功展示已保存正文')
  const currentSavedContent = editRefreshContent

  // ---------------------------------------------------------------------------
  // 7. 未保存正文禁止人工确认；编辑正文清空确认勾选
  // ---------------------------------------------------------------------------
  const confirmAck = materialCard.locator('label').filter({ hasText: '我已逐项核对正文与事实依据' }).locator('input[type=checkbox]')
  const materialConfirmButton = materialCard.getByRole('button', { name: '人工确认并生成快照' })
  await confirmAck.check()
  check(await materialConfirmButton.isEnabled(), '未保存修改时勾选确认后可人工确认')
  const unsupportedContent = `${currentSavedContent}\n我精通量子计算。`
  await materialCard.locator('textarea').fill(unsupportedContent)
  check((await confirmAck.isChecked()) === false, '正文修改后自动清空人工确认勾选状态')
  check(await confirmAck.isDisabled(), '存在未保存正文时禁止勾选人工确认')
  check(await materialConfirmButton.isDisabled(), '存在未保存正文时禁止人工确认')
  check((await materialCard.getByText(/正文有未保存修改，请先保存并重新核验后再人工确认/).count()) > 0, '未保存正文显示禁止确认原因')
  await shot(page, '14-unsaved-content-confirm-blocked.png')
  await materialCard.getByRole('button', { name: '保存修改并重新核验' }).click()
  await materialCard.getByText(/未解决断言 · [1-9]\d* 条/).waitFor({ state: 'visible' })
  check((await materialCard.getByText(/我精通量子计算/).count()) > 0, '重新核验展示未解决断言')
  check(await materialCard.getByRole('button', { name: '人工确认并生成快照' }).isDisabled(), '存在未解决断言时不能人工确认')
  check(await materialCard.getByRole('checkbox').last().isDisabled(), '存在未解决断言时禁用人工确认勾选')
  await shot(page, '15-material-unresolved-claims.png')

  const finalContent = '您好，我是林知夏。\n我掌握 Python。\n感谢您阅读这份合成求职信，我期待与团队进一步沟通。'
  await materialCard.locator('textarea').fill(finalContent)
  await materialCard.getByRole('button', { name: '保存修改并重新核验' }).click()
  await page.waitForFunction(() => !document.body.innerText.includes('未解决断言'))
  check((await materialCard.locator('textarea').inputValue()) === finalContent, '删改后重新核验保存成功')
  check(await materialCard.getByRole('button', { name: '人工确认并生成快照' }).isDisabled(), '未勾选人工确认前按钮保持禁用')
  await materialCard.locator('label').filter({ hasText: '我已逐项核对正文与事实依据' }).locator('input[type=checkbox]').check()
  await materialCard.getByRole('button', { name: '人工确认并生成快照' }).click()
  await sheet.getByText(/已由你人工确认并生成材料快照/).waitFor({ state: 'visible' })
  await materialCard.getByText(/确认快照/).first().waitFor({ state: 'visible' })
  check((await materialCard.getByText(/确认时的事实依据/).count()) > 0, '人工确认后展示确认快照与事实依据')
  const approvalSelect = sheet.getByRole('combobox', { name: '选择用于模拟投递审批的已确认材料' })
  await approvalSelect.waitFor({ state: 'visible' })
  check((await approvalSelect.innerText()).includes('请选择已确认材料快照'), '审批材料默认留空不预选')
  const createApprovalButton = sheet.getByRole('button', { name: '发起模拟投递审批' })
  check(await createApprovalButton.isDisabled(), '未主动选材不能发起审批')
  await shot(page, '16-material-confirmed-approval-empty.png')
  await selectOption(page, '选择用于模拟投递审批的已确认材料', '求职信')
  check(await createApprovalButton.isEnabled(), '主动选择已确认材料后可发起审批')

  // ---------------------------------------------------------------------------
  // 8. 旧确认材料的审批选择：未保存正文时清空选择并禁止审批
  // ---------------------------------------------------------------------------
  const confirmedUnsavedContent = `${finalContent}\n（未保存的审批前修改）`
  await materialCard.locator('textarea').fill(confirmedUnsavedContent)
  check((await approvalSelect.innerText()).includes('请选择已确认材料快照'), '修改旧确认材料正文后清空审批选择')
  check(await createApprovalButton.isDisabled(), '旧确认材料存在未保存正文时禁止发起审批')
  check(await sheet.getByText(/以下材料存在未保存正文修改/).isVisible(), '旧确认材料未保存正文时给出审批引导')
  await approvalSelect.click()
  const confirmedOptionText = await page.getByRole('option').first().innerText()
  check(confirmedOptionText.includes('含未保存修改'), '旧确认材料审批选项标注含未保存修改')
  await page.keyboard.press('Escape')
  await shot(page, '17-confirmed-unsaved-edit-clears-approval.png')
  await materialCard.locator('textarea').fill(finalContent)
  check((await sheet.getByText(/以下材料存在未保存正文修改/).count()) === 0, '恢复正文后旧确认材料审批提示清除')
  await selectOption(page, '选择用于模拟投递审批的已确认材料', '求职信')
  check(await createApprovalButton.isEnabled(), '主动选择已确认材料后可发起审批')
  await shot(page, '18-material-selected-approval-ready.png')

  // ---------------------------------------------------------------------------
  // 9. 审批：等待/拒绝无回执；批准后只一次状态转换 + 一份 simulated 回执
  // ---------------------------------------------------------------------------
  const submittedTimelineCount = () => sheet.locator('.timeline__item').filter({ hasText: '待投递 → 已投递' }).count()
  await createApprovalButton.click()
  const approvalCard = sheet.getByRole('region', { name: '模拟投递人工审批' }).first()
  await approvalCard.waitFor({ state: 'visible' })
  await approvalCard.getByRole('button', { name: '拒绝投递' }).waitFor({ state: 'visible' })
  check((await sheet.getByText('待投递').count()) > 0, '等待审批时投递仍为待投递')
  check((await submittedTimelineCount()) === 0, '等待审批时没有状态转换事件')
  check((await approvalCard.getByText(/回执渠道/).count()) === 0, '等待审批时没有回执')
  await shot(page, '19-approval-pending-no-receipt.png')

  await approvalCard.getByRole('button', { name: '拒绝投递' }).click()
  await approvalCard.getByText(/已拒绝，未执行投递/).waitFor({ state: 'visible' })
  check((await submittedTimelineCount()) === 0, '拒绝审批不产生状态转换')
  check((await approvalCard.getByText(/回执渠道/).count()) === 0, '拒绝审批没有回执')
  await shot(page, '20-approval-rejected-no-receipt.png')

  // 重新发起第二次审批并批准；同一材料快照仍被主动选中或需再次选择。
  if (!(await createApprovalButton.isEnabled())) {
    await selectOption(page, '选择用于模拟投递审批的已确认材料', '求职信')
  }
  await createApprovalButton.click()
  await page.waitForFunction(() => document.querySelectorAll('[aria-label="模拟投递人工审批"]').length === 2)
  const approveButton = sheet.getByRole('button', { name: '确认模拟投递' })
  await approveButton.waitFor({ state: 'visible' })
  await approveButton.click()
  const executedCard = sheet.locator('[aria-label="模拟投递人工审批"]').filter({
    hasText: '模拟投递已执行（仅本地记录）',
  }).first()
  await executedCard.waitFor({ state: 'visible' })
  check((await executedCard.innerText()).includes('已执行（模拟）'), '批准后审批卡片展示已执行（模拟）')
  await executedCard.locator('summary').filter({ hasText: '技术详情 / 审计信息' }).click()
  await executedCard.getByText('回执渠道').waitFor({ state: 'visible' })
  check((await executedCard.innerText()).includes('simulated'), '批准后显示 channel=simulated 回执')
  check((await submittedTimelineCount()) === 1, '批准后只产生一次状态转换')
  check((await sheet.getByText('已投递').count()) > 0, '批准后投递状态变为已投递')
  await shot(page, '21-simulated-submit-receipt.png')

  await sheet.getByRole('button', { name: '刷新投递详情' }).click()
  await page.waitForTimeout(800)
  check((await submittedTimelineCount()) === 1, '刷新后状态转换不重复')
  check((await sheet.getByText('已投递').count()) > 0, '刷新后仍为已投递')
  check((await sheet.locator('[aria-label="模拟投递人工审批"]').count()) === 2, '刷新后审批记录不重复生成')
  check((await page.getByRole('button', { name: '刷新投递详情' }).isVisible()), '刷新动作完成')
  await shot(page, '22-after-refresh-idempotent.png')

  // 只读校验真实后端事实（不是驱动流程的写接口）
  const workspaceResponse = await fetch(`${apiUrl}/api/applications/workspace`)
  const workspaceBody = await workspaceResponse.json()
  const mainlineItem = workspaceBody.items.find((item) => item.application.job.company === '青禾验收合成科技')
  check(Boolean(mainlineItem), '后端工作区存在主线投递记录')
  const detailResponse = await fetch(`${apiUrl}/api/applications/${mainlineItem.application.application_id}/detail`)
  const detail = await detailResponse.json()
  check(detail.application.status === 'submitted', '后端主线投递状态为 submitted')
  check(detail.status_events.length === 1 && detail.status_events[0].to_status === 'submitted', '后端仅一条 submitted 状态事件')
  const validReceipts = detail.approvals.filter((item) => item.receipt && item.receipt.channel === 'simulated')
  check(validReceipts.length === 1, '后端仅一份 channel=simulated 回执')
  const rejectedApprovals = detail.approvals.filter((item) => item.executionStatus === 'rejected')
  check(rejectedApprovals.length === 1 && rejectedApprovals[0].receipt == null, '后端拒绝审批没有回执')
  check(detail.materials.length === 1 && detail.materials[0].confirmed !== null, '后端存在经人工确认的材料快照')
  check(detail.materials[0].confirmed.resume_confirmed_at != null, '材料确认快照绑定已确认简历')
  console.log('BACKEND_DETAIL', JSON.stringify({
    applicationId: mainlineItem.application.application_id,
    status: detail.application.status,
    statusEventCount: detail.status_events.length,
    approvals: detail.approvals.map((item) => ({ status: item.executionStatus, channel: item.receipt?.channel ?? null })),
    materialRevision: detail.materials[0].revision,
  }))

  // ---------------------------------------------------------------------------
  // 10. 简历版本切换：旧草稿提示重新生成、历史确认快照保留、新草稿绑定 V2
  // ---------------------------------------------------------------------------
  await sheet.getByRole('button', { name: '关闭投递详情' }).click()
  await sheet.waitFor({ state: 'hidden' })
  const throwaway = await openDetail('青禾引导合成科技')
  const sheetT = throwaway.sheet
  let workspaceT = throwaway.workspace
  await workspaceT.getByText(/可信上下文已就绪/).waitFor({ state: 'visible' })
  const consentCheckboxT = () => workspaceT.locator('label').filter({ hasText: '我已知悉并同意' }).locator('input[type=checkbox]')

  // 在 V1 下先确认一份求职信，再保留一份未确认的打招呼话术草稿。
  await selectOption(page, '选择要生成的材料类型', '求职信')
  await consentCheckboxT().check()
  await workspaceT.getByRole('button', { name: /生成材料草稿/ }).click()
  const coverCardT = workspaceT.locator('article.material-card').filter({ hasText: '求职信' }).first()
  await coverCardT.waitFor({ state: 'visible' })
  await coverCardT.locator('label').filter({ hasText: '我已逐项核对正文与事实依据' }).locator('input[type=checkbox]').check()
  await coverCardT.getByRole('button', { name: '人工确认并生成快照' }).click()
  await sheetT.getByText(/已由你人工确认并生成材料快照/).waitFor({ state: 'visible' })
  await coverCardT.getByText(/确认快照/).first().waitFor({ state: 'visible' })

  await selectOption(page, '选择要生成的材料类型', '打招呼话术')
  await consentCheckboxT().check()
  await workspaceT.getByRole('button', { name: /生成材料草稿/ }).click()
  const greetingCardT = workspaceT.locator('article.material-card').filter({ hasText: '打招呼话术' }).first()
  await greetingCardT.waitFor({ state: 'visible' })
  const throwawayBefore = await fetchDetailForCompany('青禾引导合成科技')
  const oldCover = throwawayBefore.detail.materials.find((item) => item.material_type === 'cover_letter')
  const oldGreeting = throwawayBefore.detail.materials.find((item) => item.material_type === 'greeting')
  const v1ResumeAt = oldCover.confirmed.resume_confirmed_at
  check(
    Date.parse(oldGreeting.draft.resume_confirmed_at) === Date.parse(v1ResumeAt),
    '切换前草稿与确认快照均绑定 V1 简历',
  )

  await page.goto(`${webUrl}/resume`, { waitUntil: 'networkidle' })
  await page.getByRole('region', { name: '简历确认状态' }).getByText(/当前简历已确认/).waitFor({ state: 'visible' })
  await page.getByRole('button', { name: '编辑信息' }).click()
  await page.getByPlaceholder('按实际信息填写').fill('林知夏（V2）')
  await page.getByRole('button', { name: '保存草稿' }).click()
  await page.getByRole('button', { name: '编辑信息' }).waitFor({ state: 'visible' })
  await page.getByRole('region', { name: '简历待确认状态' }).waitFor({ state: 'visible' })
  await page.getByRole('button', { name: /确认并使用 V2/ }).click()
  const v2ConfirmDialog = page.getByRole('dialog').filter({ hasText: '确认并使用这份简历' })
  await v2ConfirmDialog.waitFor({ state: 'visible' })
  await v2ConfirmDialog.getByRole('checkbox').check()
  await v2ConfirmDialog.getByRole('button', { name: /确认并生成 V2/ }).click()
  await page.getByRole('region', { name: '简历确认状态' }).getByText(/当前生效版本 V2/).waitFor({ state: 'visible' })
  const activeInfo = await (await fetch(`${apiUrl}/api/resumes/active`)).json()

  await page.goto(`${webUrl}/applications`, { waitUntil: 'networkidle' })
  const throwawayAfterSwitch = await openDetail('青禾引导合成科技')
  workspaceT = throwawayAfterSwitch.workspace
  const sheetAfterSwitch = throwawayAfterSwitch.sheet
  await workspaceT.getByText(/可信上下文已就绪/).waitFor({ state: 'visible' })
  const coverCardV2 = workspaceT.locator('article.material-card').filter({ hasText: '求职信' }).first()
  const greetingCardV2 = workspaceT.locator('article.material-card').filter({ hasText: '打招呼话术' }).first()
  await coverCardV2.waitFor({ state: 'visible' })
  await greetingCardV2.waitFor({ state: 'visible' })
  check((await coverCardV2.getByText(/历史简历版本快照/).count()) > 0, '旧确认快照保留并标注历史简历版本')
  check((await coverCardV2.getByText(/确认快照/).count()) > 0, '历史确认快照仍完整展示')
  check((await greetingCardV2.getByText(/草稿基于旧版已确认简历，需重新生成/).count()) > 0, '旧简历草稿明确提示重新生成')
  check(await greetingCardV2.getByRole('button', { name: '保存修改并重新核验' }).isDisabled(), '旧简历草稿禁止保存修改')
  check(await greetingCardV2.getByRole('checkbox').last().isDisabled(), '旧简历草稿禁止勾选人工确认')
  check(await greetingCardV2.getByRole('button', { name: '人工确认并生成快照' }).isDisabled(), '旧简历草稿禁止人工确认')
  await greetingCardV2.getByText(/草稿基于旧版已确认简历，需重新生成/).scrollIntoViewIfNeeded()
  await shot(page, '23-resume-v2-stale-draft-history-snapshot.png')

  const approvalSelectT = sheetAfterSwitch.getByRole('combobox', { name: '选择用于模拟投递审批的已确认材料' })
  await approvalSelectT.waitFor({ state: 'visible' })
  await approvalSelectT.click()
  const historicalOptionText = await page.getByRole('option').first().innerText()
  check(historicalOptionText.includes('历史简历快照'), '历史确认快照在审批选项中明确标注')
  await page.getByRole('option').first().click()
  await sheetAfterSwitch.getByText(/所选为历史简历版本快照/).waitFor({ state: 'visible' })
  check(await sheetAfterSwitch.getByText(/所选为历史简历版本快照/).isVisible(), '选择历史快照后明确提示审批使用历史正文')
  check(await sheetAfterSwitch.getByRole('button', { name: '发起模拟投递审批' }).isEnabled(), '历史确认快照仍可显式选择用于审批')
  await sheetAfterSwitch.getByText(/所选为历史简历版本快照/).scrollIntoViewIfNeeded()
  await shot(page, '24-resume-v2-historical-snapshot-approval-warning.png')

  await greetingCardV2.getByRole('button', { name: '选择此类材料重新生成' }).click()
  await consentCheckboxT().check()
  await workspaceT.getByRole('button', { name: /生成材料草稿/ }).click()
  await sheetAfterSwitch.getByText(/已生成材料草稿/).waitFor({ state: 'visible' })
  await page.waitForFunction(() => document.querySelectorAll('article.material-card').length === 3)
  const regeneratedGreetingCard = workspaceT.locator('article.material-card').filter({ hasText: '打招呼话术' }).first()
  check((await regeneratedGreetingCard.getByText(/草稿基于旧版已确认简历/).count()) === 0, '重新生成的草稿绑定当前已确认简历')
  check((await workspaceT.locator('article.material-card').filter({ hasText: '求职信' }).first().getByText(/历史简历版本快照/).count()) > 0, '重新生成不覆盖历史确认快照')
  const regeneratedEditor = regeneratedGreetingCard.locator('textarea')
  const regeneratedValue = await regeneratedEditor.inputValue()
  await regeneratedEditor.fill(`${regeneratedValue}\n感谢您关注这个岗位。`)
  check(await regeneratedGreetingCard.getByRole('button', { name: '保存修改并重新核验' }).isEnabled(), '新简历版本草稿可正常编辑核验')
  await shot(page, '25-resume-v2-regenerated-draft.png')

  const throwawayAfter = await fetchDetailForCompany('青禾引导合成科技')
  const oldCoverAfter = throwawayAfter.detail.materials.find((item) => item.material_id === oldCover.material_id)
  const newGreetingDraft = throwawayAfter.detail.materials.find(
    (item) => item.material_type === 'greeting'
      && item.draft
      && Date.parse(item.draft.resume_confirmed_at) === Date.parse(activeInfo.confirmed_at)
      && item.material_id !== oldGreeting.material_id,
  )
  check(Date.parse(oldCoverAfter.confirmed.resume_confirmed_at) === Date.parse(v1ResumeAt), '切换简历后历史确认快照仍绑定 V1')
  check(Boolean(newGreetingDraft), '重新生成的草稿绑定当前已确认简历 V2')
  check(throwawayAfter.detail.materials.length === 3, '重新生成新增工作区且保留历史快照')

  // ---------------------------------------------------------------------------
  // 11. 人工确认 409：未重载/重载失败禁止全部写操作，重载成功后恢复且保留冲突文本
  // ---------------------------------------------------------------------------
  const pageC = await context.newPage()
  pageC.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(`[pageC] ${message.text()}`)
  })
  pageC.on('pageerror', (error) => consoleErrors.push(`[pageC] ${error.stack || error.message}`))
  await pageC.goto(`${webUrl}/applications`, { waitUntil: 'networkidle' })
  await pageC.getByRole('row', { name: /查看 青禾引导合成科技.*的投递详情/ }).first().click()
  const sheetC = pageC.getByRole('dialog').filter({ hasText: '投递详情' })
  const workspaceC = sheetC.getByRole('region', { name: '投递材料工作区' })
  await workspaceC.getByText(/可信上下文已就绪/).waitFor({ state: 'visible' })
  const newGreetingCardC = workspaceC.locator('article.material-card')
    .filter({ hasText: '打招呼话术' })
    .filter({ hasNotText: '草稿基于旧版已确认简历，需重新生成' })
    .first()
  await newGreetingCardC.waitFor({ state: 'visible' })
  const editorC = newGreetingCardC.locator('textarea')
  const generateSelectC = workspaceC.getByRole('combobox', { name: '选择要生成的材料类型' })
  const consentC = workspaceC.locator('label').filter({ hasText: '我已知悉并同意' }).locator('input[type=checkbox]')
  const generateButtonC = workspaceC.getByRole('button', { name: /生成材料草稿/ })
  const saveButtonC = newGreetingCardC.getByRole('button', { name: '保存修改并重新核验' })
  const confirmAckC = newGreetingCardC.locator('label').filter({ hasText: '我已逐项核对正文与事实依据' }).locator('input[type=checkbox]')
  const confirmButtonC = newGreetingCardC.getByRole('button', { name: '人工确认并生成快照' })
  const approvalSelectC = sheetC.getByRole('combobox', { name: '选择用于模拟投递审批的已确认材料' })
  const createApprovalButtonC = sheetC.getByRole('button', { name: '发起模拟投递审批' })
  const transitionButtonC = sheetC.getByRole('button', { name: '撤回 / 取消投递' })
  const conflictPanelC = newGreetingCardC.locator('[aria-label="冲突文本保留区"]')
  const restoreConflictButtonC = newGreetingCardC.getByRole('button', { name: '恢复冲突文本到编辑框' })
  const assertConflictBlockedC = async (phase) => {
    check(await generateSelectC.isDisabled(), `确认冲突 ${phase}禁止继续选择生成材料类型`)
    check(await consentC.isDisabled(), `确认冲突 ${phase}禁止勾选模型授权`)
    check(await generateButtonC.isDisabled(), `确认冲突 ${phase}禁止继续生成材料`)
    check(await editorC.isDisabled(), `确认冲突 ${phase}禁止继续编辑材料正文`)
    check(await saveButtonC.isDisabled(), `确认冲突 ${phase}禁止继续保存材料`)
    check(await confirmAckC.isDisabled(), `确认冲突 ${phase}禁止勾选人工确认`)
    check(await confirmButtonC.isDisabled(), `确认冲突 ${phase}禁止人工确认`)
    check(await approvalSelectC.isDisabled(), `确认冲突 ${phase}禁止继续选择审批材料`)
    check(await createApprovalButtonC.isDisabled(), `确认冲突 ${phase}禁止发起审批`)
    check(await transitionButtonC.isDisabled(), `确认冲突 ${phase}禁止状态推进`)
    check(await sheetC.getByText('投递详情已过期，审批选择与处理已暂停').isVisible(), `确认冲突 ${phase}暂停审批操作`)
    check(await conflictPanelC.isVisible(), `确认冲突 ${phase}保留独立冲突文本区`)
  }

  check((await editorC.inputValue()) === regeneratedValue, '确认冲突前窗口保持旧版本草稿')
  await selectOption(pageC, '选择用于模拟投递审批的已确认材料', '求职信')
  check(await createApprovalButtonC.isEnabled(), '确认冲突前审批按钮可正常使用')
  check(await transitionButtonC.isEnabled(), '确认冲突前状态推进可正常使用')
  await confirmAckC.check()
  check(await confirmButtonC.isEnabled(), '确认冲突前人工确认按钮可正常使用')

  await regeneratedGreetingCard.getByRole('button', { name: '保存修改并重新核验' }).click()
  await sheetAfterSwitch.getByText(/已保存修改并重新核验/).waitFor({ state: 'visible' })
  const savedGreetingDetail = await fetchDetailForCompany('青禾引导合成科技')
  const savedGreeting = savedGreetingDetail.detail.materials.find((item) => item.material_id === newGreetingDraft.material_id)
  check(Boolean(savedGreeting?.draft), '确认冲突前置：服务端已更新草稿版本')
  const savedGreetingContent = savedGreeting.draft.content

  await confirmButtonC.click()
  await workspaceC.getByText('检测到材料版本或确认状态冲突').waitFor({ state: 'visible' })
  check((await editorC.inputValue()) === regeneratedValue, '确认 409 后旧窗口正文未丢失')
  check((await conflictPanelC.textContent()).includes(regeneratedValue), '确认 409 后独立保留冲突文本')
  check(await restoreConflictButtonC.isDisabled(), '确认 409 后未重载前禁止恢复覆盖')
  await assertConflictBlockedC('尚未重载前')
  await conflictPanelC.scrollIntoViewIfNeeded()
  await shot(pageC, '26-confirm-conflict-operations-blocked.png')

  let failNextDetailGetForC = false
  await pageC.route('**/api/applications/*/detail', async (route) => {
    if (failNextDetailGetForC) {
      failNextDetailGetForC = false
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { code: 'acceptance_refresh_failure_c', message: '合成验收：确认冲突窗口刷新详情临时失败' } }),
      })
      return
    }
    await route.continue()
  })
  failNextDetailGetForC = true
  await workspaceC.getByRole('button', { name: /重新加载投递详情/ }).first().click()
  await workspaceC.getByText(/重新加载投递详情失败/).waitFor({ state: 'visible' })
  check((await editorC.inputValue()) === regeneratedValue, '确认 409 后重载失败仍保留旧窗口正文')
  check(await restoreConflictButtonC.isDisabled(), '确认 409 后重载失败仍禁止恢复覆盖')
  await assertConflictBlockedC('重载失败后仍')
  await shot(pageC, '27-confirm-conflict-reload-failed-still-blocked.png')

  await sheetC.getByRole('button', { name: '重试' }).first().click()
  await pageC.waitForFunction(
    (expected) => {
      const cards = [...document.querySelectorAll('article.material-card')]
      const card = cards.find((item) => item.innerText.includes('打招呼话术') && !item.innerText.includes('草稿基于旧版已确认简历'))
      const textarea = card?.querySelector('textarea')
      return textarea
        && textarea.value === expected
        && !document.body.innerText.includes('检测到材料版本或确认状态冲突')
        && !document.body.innerText.includes('重新加载投递详情失败')
    },
    savedGreetingContent,
  )
  check((await editorC.inputValue()) === savedGreetingContent, '确认 409 重载成功后展示服务端最新正文')
  check((await conflictPanelC.textContent()).includes(regeneratedValue), '确认 409 重载成功后仍独立保留冲突文本')
  const backendAfterConfirmConflict = await fetchDetailForCompany('青禾引导合成科技')
  const materialAfterConfirmConflict = backendAfterConfirmConflict.detail.materials.find(
    (item) => item.material_id === newGreetingDraft.material_id,
  )
  check(
    materialAfterConfirmConflict.draft.content === savedGreetingContent && materialAfterConfirmConflict.confirmed === null,
    '确认冲突重载与恢复不会自动覆盖服务端正文或自动确认',
  )
  check(await generateSelectC.isEnabled(), '确认 409 重载成功后恢复生成材料选择')
  check(await consentC.isEnabled(), '确认 409 重载成功后恢复模型授权勾选')
  check(!(await editorC.isDisabled()), '确认 409 重载成功后恢复编辑材料正文')
  check(await confirmAckC.isEnabled(), '确认 409 重载成功后恢复人工确认勾选')
  check(await approvalSelectC.isEnabled(), '确认 409 重载成功后恢复审批材料选择')
  check(await transitionButtonC.isEnabled(), '确认 409 重载成功后恢复状态推进')
  await confirmAckC.check()
  check(await confirmButtonC.isEnabled(), '确认 409 重载成功后恢复人工确认')
  await selectOption(pageC, '选择用于模拟投递审批的已确认材料', '求职信')
  check(await createApprovalButtonC.isEnabled(), '确认 409 重载成功后恢复发起审批')
  check(await restoreConflictButtonC.isEnabled(), '确认 409 重载成功后允许手动恢复冲突文本')
  await restoreConflictButtonC.click()
  check((await editorC.inputValue()) === regeneratedValue, '确认 409 重载成功后可手动恢复冲突文本')
  check(await saveButtonC.isEnabled(), '确认 409 重载成功后恢复保存操作')
  await shot(pageC, '28-confirm-conflict-reloaded-restored.png')
} catch (error) {
  failure = error
  console.error('ACCEPTANCE_FAILED', error.stack || String(error))
  process.exitCode = 1
} finally {
  try {
    if (browser) await browser.close()
  } catch {
    // ignore
  }
  stopChild(viteProcess)
  stopChild(apiProcess)
  const report = {
    ok: failure === null,
    backend,
    runtimeDir,
    screenshotsDir,
    checks,
    consoleErrors,
    error: failure ? String(failure.stack || failure.message || failure) : null,
  }
  fs.writeFileSync(reportPath, JSON.stringify(report, null, 2), 'utf8')
  console.log(`REPORT ${reportPath}`)
}
