import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Board, Job, Notice, View, ViewId } from '../types'

const PANE = 'job-panel'
const TITLE = '岗位面板'
const ROOT = '/path/to/job-agent'
const PYTHON = `${ROOT}/EasonPilot/.venv/bin/python`
const REFRESH_MS = 10_000

const board = atom({ plugin: 'job-panel', key: 'board' } as const, null, { shape: 'board-4' })
const view = atom({ plugin: 'job-panel', key: 'view' } as const, { view: 'new', advice: '', resume: '', term: '', sort: 'advice', page: 0 }, { shape: 'view-3' })
// confirm: the button pressed once that asks for a second press ("<id>:<status>")
const notice = atom({ plugin: 'job-panel', key: 'notice' } as const, { text: '', confirm: '' }, { shape: 'notice-1' })

const VIEWS: [ViewId, string][] = [['new', '新找到'], ['queued', '待投'], ['todo', '等你处理'], ['done', '已投'], ['dropped', '不投']]
const ADVICE_COLOR = { 建议投: 'success', 先确认: 'warning', 不建议投: 'error', '没读到 JD': 'warning' } as const
// These record that an application went out, so one stray press must not do it.
const NEEDS_CONFIRM = ['投递成功', '已手动投']
const TERMS = ['夏季实习', '日常实习', '时间没写明']
const SORTS: [string, string][] = [['advice', '建议优先'], ['found', '最新找到'], ['deadline', '快截止的'], ['fit', '合适度']]
const HOW: Record<string, string> = { account: 'Workday：自动投会用你的邮箱注册账号', manual: '这个网站只能自己投' }

async function panel($: EngineInterface, args: string[]): Promise<Record<string, unknown>> {
  const ran = await $.process.run([PYTHON, '-B', '找岗位/panel.py', ...args], { cwd: ROOT })
  if (ran.exitCode !== 0) throw new Error(ran.stderr.trim().split('\n').pop() || '读不到总表')
  return JSON.parse(ran.stdout) as Record<string, unknown>
}

async function say($: EngineInterface, text: string, confirm = ''): Promise<void> {
  await update($, notice, (): Notice => ({ text, confirm }))
}

let isOpen = false
let asked = 0 // answers that come back after a newer question are dropped

async function refresh($: EngineInterface): Promise<void> {
  const mine = ++asked
  const v = await read($, view)
  try {
    const got = (await panel($, ['show', '--view', v.view, '--advice', v.advice, '--resume', v.resume, '--term', v.term, '--sort', v.sort, '--page', String(v.page)])) as unknown as Board
    if (mine !== asked) return // a later press asked for something else
    if (JSON.stringify(got) !== JSON.stringify(await read($, board))) await update($, board, () => got)
    if ((await read($, notice)).text.startsWith('读不到总表')) await say($, '')
  } catch (error) {
    if (mine === asked) await say($, `读不到总表：${error instanceof Error ? error.message : String(error)}`)
  }
}

async function look($: EngineInterface, change: Partial<View>): Promise<void> {
  await update($, view, now => ({ ...now, page: 0, ...change }))
  await say($, '')
  await refresh($)
}

async function move($: EngineInterface, job: Job, to: string, label: string): Promise<void> {
  const id = `${job.id}:${to}`
  if (NEEDS_CONFIRM.includes(to) && (await read($, notice)).confirm !== id) {
    return say($, `再点一次，把 ${job.company} 标记为“${to}”`, id)
  }
  try {
    const got = await panel($, ['move', job.id, to])
    await say($, got.ok ? `${job.company}：${label}，现在是“${String(got.status)}”` : '没有改成：这个岗位的状态刚刚变了')
  } catch (error) {
    await say($, `没有改成：${error instanceof Error ? error.message : String(error)}`)
  }
  await refresh($)
}

function due(job: Job, today: string): { text: string; isNear: boolean } {
  if (!job.deadline) return { text: '没写截止日期', isNear: false }
  const days = Math.round((Date.parse(job.deadline) - Date.parse(today)) / 86_400_000)
  const [, month, day] = job.deadline.split('-').map(Number)
  const left = days < 0 ? '已过期' : days === 0 ? '今天' : `还有 ${days} 天`
  return { text: `${month} 月 ${day} 日截止（${left}${job.deadline_why.startsWith('要核实') ? '，要核实' : ''}）`, isNear: days <= 10 }
}

// Asks Claude, in the person's name, to submit all that wait in 待投. Nothing is submitted here.
async function batch($: EngineInterface, waiting: number): Promise<void> {
  const id = `batch:${waiting}`
  if ((await read($, notice)).confirm !== id) return say($, `再点一次，让 Claude 开始投这 ${waiting} 个岗位`, id)
  try {
    const now = (await panel($, ['show', '--view', 'queued'])) as unknown as Board
    if (now.queued.length === 0) return say($, '待投里没有岗位了')
    await say($, `已把 ${now.queued.length} 个岗位交给对话里的 Claude`)
    await $.prompt.submit({
      text: `批量投递总表里“待投”的这 ${now.queued.length} 个岗位：\n${now.queued.map(name => `- ${name}`).join('\n')}\n投完告诉我每个的结果。有需要我决定的先问我。`,
      asUser: true,
      consent: '在面板上点了两次“批量投递”',
    })
  } catch (error) {
    await say($, `没有投：${error instanceof Error ? error.message : String(error)}`)
  }
  await refresh($)
}

async function open($: EngineInterface): Promise<boolean> {
  isOpen = true
  void refresh($)
  return (await $.ui.open({ id: PANE, title: TITLE, columns: 56 })).isPlaced
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'jobs', description: '打开岗位面板' })
    $.clock.every(REFRESH_MS, () => {
      if (isOpen) void refresh($)
    })
    void open($)
    return next(e)
  })

  on('command.run', { command: 'jobs' }, async $ => {
    const isPlaced = await open($)
    return { text: isPlaced ? '岗位面板已打开。' : '岗位面板已准备好，但这个窗口现在显示不了侧边面板。' }
  })

  on('ui.close', async ($, e, next) => {
    if (e.id === PANE) isOpen = false
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Link, Select, Text } = $.ui.resolve(e)
    const b = await read($, board)
    const v = await read($, view)
    const n = await read($, notice)
    if (b === null) return <Text dimColor>{n.text || '正在读岗位总表……'}</Text>

    const doing = b.running.length > 0 ? b.running.join('，') : '没有程序在运行'
    const status = b.current ? `${doing}：${b.current}` : doing
    if (e.props.placement === 'widget') {
      return (
        <Box flexDirection="column">
          <Text weight="medium">{status}</Text>
          <Text dimColor>待投 {b.counts.queued}，等你处理 {b.counts.todo}</Text>
        </Box>
      )
    }

    const pick = (key: 'advice' | 'resume', all: string) => (
      <Select
        key={key}
        options={[{ value: 'all', label: all }, ...[...new Set([...b.options[key], ...(v[key] ? [v[key]] : [])])].map(value => ({ value, label: value }))]}
        value={v[key] || 'all'}
        onSelect={value => void look($, { [key]: value === 'all' ? '' : value })}
      />
    )

    const isConfirming = n.confirm.startsWith('batch:')

    return (
      <Box flexDirection="column" gap="md">
        <Box flexDirection="column">
          <Text weight="medium">{status}</Text>
          <Text dimColor size="footnote">今天提交了 {b.submitted_today} 个，还能自动投的有 {b.ammo} 个</Text>
        </Box>

        <Box flexWrap="wrap" gap="xs">
          {VIEWS.map(([id, label]) => (
            <Button key={`view-${id}`} variant={v.view === id ? 'primary' : 'secondary'} onPress={() => void look($, { view: id, advice: '', resume: '' })}>
              {`${label} ${b.counts[id]}`}
            </Button>
          ))}
        </Box>

        <Box flexWrap="wrap" gap="xs">
          {['', ...TERMS].map(term => (
            <Button key={`term-${term || 'all'}`} variant={v.term === term ? 'primary' : 'secondary'} onPress={() => void look($, { term, advice: '', resume: '' })}>
              {`${term || '全部实习'} ${term ? (b.terms[term] ?? 0) : b.counts[v.view]}`}
            </Button>
          ))}
        </Box>

        <Box flexWrap="wrap" gap="xs" alignItems="center">
          <Text dimColor size="footnote">排序</Text>
          {SORTS.map(([id, label]) => (
            <Button key={`sort-${id}`} variant={v.sort === id ? 'primary' : 'secondary'} onPress={() => void look($, { sort: id })}>{label}</Button>
          ))}
        </Box>

        {v.view === 'new' && <Box flexWrap="wrap" gap="xs">{pick('advice', '全部建议')}{pick('resume', '全部简历')}</Box>}
        {v.view === 'queued' && b.counts.queued > 0 && (
          <Box flexDirection="column" gap="xs">
            <Box flexWrap="wrap" gap="xs">
              {b.queued.length > 0 && <Button key="batch" variant="primary" onPress={() => void batch($, b.queued.length)}>{isConfirming ? '再点一次确认' : `批量投递（${b.queued.length}）`}</Button>}
              <Button
                key="trial"
                onPress={() => {
                  void $.prompt.submit({ text: '试填总表里“待投”的岗位：只试填，不提交。填完告诉我每个岗位填了什么、哪里要我补。', asUser: true, consent: '点了面板上的“试填这些岗位”' })
                }}
              >
                试填这些岗位
              </Button>
            </Box>
            <Text dimColor size="footnote">“批量投递”会让 Claude 真的去投；“试填”只填表，不提交。</Text>
          </Box>
        )}
        {n.text !== '' && <Text color="warning">{n.text}</Text>}

        {b.rows.length === 0 && <Text dimColor>{v.view === 'queued' ? '还没有待投的岗位。跟大总管说今天投几个，他会列名单给你。' : '这里没有岗位。'}</Text>}
        {b.rows.map(job => (
          <Box key={job.id} flexDirection="column" gap="xs" borderStyle="round" borderColor="border" padding="sm">
            <Box flexDirection="column">
              <Text weight="semibold">{job.title}</Text>
              {job.term !== '' && <Text size="footnote" weight="semibold">{job.term}</Text>}
              <Text>{[job.company, job.location].filter(Boolean).join(' · ')}</Text>
              <Text size="footnote" color={due(job, b.today).isNear ? 'warning' : 'inactive'}>{due(job, b.today).text}</Text>
              <Text size="footnote" dimColor>{[`${job.found_at.slice(5, 16).replace('T', ' ')} 找到`, job.fit === null ? '' : `合适度 ${job.fit}（参考）`].filter(Boolean).join(' · ')}</Text>
            </Box>
            {(job.advice || job.note) !== '' && (
              <Text size="footnote" maxLines={3}>
                {job.advice !== '' && <Text weight="semibold" color={ADVICE_COLOR[job.advice as keyof typeof ADVICE_COLOR] ?? 'inactive'}>{job.advice}</Text>}
                {job.note ? `${job.advice ? '：' : ''}${job.note}` : ''}
              </Text>
            )}
            {job.resume !== '' && <Text size="footnote" maxLines={2}>简历：{job.resume}<Text dimColor>{job.resume_why ? `（${job.resume_why}）` : ''}</Text></Text>}
            {job.applied_before && v.view !== 'done' && <Text size="footnote" color="warning">你以前投过这家公司</Text>}
            {HOW[job.how] !== undefined && ['新找到', '待投'].includes(job.status) && <Text size="footnote" color="warning">{HOW[job.how]}</Text>}
            {v.view !== 'new' && <Text size="footnote" dimColor>{[job.status, job.reason, job.trial, job.final_check && `总核对：${job.final_check}`].filter(Boolean).join(' · ')}</Text>}
            <Box flexWrap="wrap" gap="sm" alignItems="center">
              {Object.entries(job.moves).map(([to, label]) => (
                <Button key={`${job.id}:${to}`} variant={to === '待投' ? 'primary' : 'secondary'} onPress={() => void move($, job, to, label)}>
                  {n.confirm === `${job.id}:${to}` ? '再点一次确认' : label}
                </Button>
              ))}
              <Link href={job.url}>投递链接</Link>
            </Box>
          </Box>
        ))}

        {b.pages > 1 && (
          <Box gap="sm" alignItems="center">
            {b.page > 0 && <Button key="prev" onPress={() => void look($, { page: b.page - 1 })}>上一页</Button>}
            <Text dimColor>第 {b.page + 1} / {b.pages} 页，共 {b.total} 个</Text>
            {b.page + 1 < b.pages && <Button key="next" onPress={() => void look($, { page: b.page + 1 })}>下一页</Button>}
          </Box>
        )}
      </Box>
    )
  })
}
