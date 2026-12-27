import { expect, mock, test } from 'claude-code/testing'

const PANE = {
  plugin: 'job-panel', component: 'Pane', requestId: 'job-panel', surface: 'desktop',
  props: { title: '岗位面板', isFocused: false, bodyColumns: 56, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const
const job = {
  id: 'j1', company: 'Acme', title: 'Data Intern', location: 'NYC', url: 'https://example.com/1', advice: '建议投', note: '合适', resume: '数据科学',
  resume_why: '要做模型', status: '新找到', reason: '', trial: '', final_check: '', how: 'account', applied_before: true, term: '日常实习', term_why: 'JD 写着每周 20 小时',
  fit: 80, found_at: '2026-12-22T09:30:38', deadline: '2026-12-26', deadline_why: 'Closing Date: 26th December 2026', moves: {},
}
const data = {
  ok: true, running: [], current: '', counts: { new: 9, queued: 1, todo: 1, done: 0, dropped: 0 }, ammo: 9, submitted_today: 0,
  terms: { 夏季实习: 8, 日常实习: 1, 时间没写明: 0 }, options: { advice: ['建议投'], resume: ['数据科学'] }, total: 9, page: 0, pages: 2, rows: [job], queued: ['Acme — Data Intern（j1）'], today: '2026-12-22',
}

function engine(on: any, over: Record<string, unknown> = {}) {
  const runs: string[][] = []
  const prompts: any[] = []
  on('command.register', () => ({ value: { command: 'jobs' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  const clock = mock.clock(on)
  on('session.start', (_: unknown, e: any) => ({ cwd: e.cwd }))
  on('prompt.submit', (_: unknown, e: any) => { prompts.push(e); return { text: e.text } })
  on('process.run', (_: unknown, e: any) => {
    const args = e.argv.slice(3) as string[]
    runs.push(args)
    const out = args[0] === 'move' ? { ok: true, status: args[2] } : { ...data, ...over }
    return { value: { exitCode: 0, stdout: JSON.stringify(out), stderr: '' } }
  })
  return { runs, prompts, clock }
}

test('shows a job with its advice and resume, without buttons to choose it', async ($, on) => {
  const { runs, clock } = engine(on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(10_000)
  const ui = await $.ui.mount(PANE)
  expect((await ui.find({ type: 'Text' }))?.text).toBe('没有程序在运行')
  for (const words of [/Data Intern/, /建议投/, /数据科学/, /以前投过/, /没有程序在运行/]) expect(await ui.find({ type: 'Text', text: words })).toBeDefined()
  for (const key of ['j1:待投', 'j1:不投', 'pick-j1', 'batch']) expect(await ui.find({ key })).toBeUndefined()
  await ui.press({ key: 'next' })
  expect(runs[runs.length - 1]?.slice(-2)).toEqual(['--page', '1'])
  await ui.unmount()
})

test('saying an application went out takes two presses', async ($, on) => {
  const { runs, clock } = engine(on, { rows: [{ ...job, status: '没确认', moves: { 投递成功: '确认投成功了' } }] })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(10_000)
  const ui = await $.ui.mount(PANE)
  await ui.press({ key: 'j1:投递成功' })
  expect(runs.some(r => r[0] === 'move')).toBe(false)
  await ui.press({ key: 'j1:投递成功' })
  expect(runs.filter(r => r[0] === 'move').length).toBe(1)
  await ui.unmount()
})

test('the trial button asks for a trial fill only', async ($, on) => {
  const { prompts, clock } = engine(on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(10_000)
  const ui = await $.ui.mount(PANE)
  expect(await ui.find({ key: 'trial' })).toBeUndefined()
  await ui.press({ key: 'view-queued' })
  await ui.press({ key: 'trial' })
  expect(prompts.length).toBe(1)
  expect(prompts[0].text).toMatch(/只试填，不提交/)
  await ui.unmount()
})

test('the season buttons show how many and filter the list', async ($, on) => {
  const { runs, clock } = engine(on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(10_000)
  const ui = await $.ui.mount(PANE)
  expect(await ui.find({ type: 'Text', text: /^日常实习$/ })).toBeDefined()
  await ui.press({ key: 'term-日常实习' })
  const last = runs[runs.length - 1] ?? []
  expect(last[last.indexOf('--term') + 1]).toBe('日常实习')
  await ui.unmount()
})

test('from 待投 it sends the names of the waiting jobs', async ($, on) => {
  const { prompts, clock } = engine(on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(10_000)
  const ui = await $.ui.mount(PANE)
  await ui.press({ key: 'view-queued' })
  await ui.press({ key: 'batch' })
  expect(prompts.length).toBe(0)
  await ui.press({ key: 'batch' })
  expect(prompts.length).toBe(1)
  expect(prompts[0].text).toMatch(/Acme — Data Intern（j1）/)
  await ui.unmount()
})

test('sorting asks for the order and the deadline is shown', async ($, on) => {
  const { runs, clock } = engine(on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(10_000)
  const ui = await $.ui.mount(PANE)
  expect(await ui.find({ type: 'Text', text: /12 月 26 日截止（还有 4 天）/ })).toBeDefined()
  await ui.press({ key: 'sort-deadline' })
  const last = runs[runs.length - 1] ?? []
  expect(last[last.indexOf('--sort') + 1]).toBe('deadline')
  await ui.unmount()
})
