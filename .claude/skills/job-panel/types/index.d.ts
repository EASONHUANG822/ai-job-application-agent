export type ViewId = 'new' | 'queued' | 'todo' | 'done' | 'dropped'
export type Job = {
  id: string
  company: string
  title: string
  location: string
  url: string
  advice: string
  note: string
  resume: string
  resume_why: string
  status: string
  reason: string
  trial: string
  final_check: string
  how: string
  term: string
  term_why: string
  applied_before: boolean
  fit: number | null
  found_at: string
  deadline: string
  deadline_why: string
  moves: Record<string, string>
}
export type Board = {
  running: string[]
  current: string
  counts: Record<ViewId, number>
  ammo: number
  submitted_today: number
  options: { advice: string[]; resume: string[] }
  terms: Record<string, number>
  total: number
  page: number
  pages: number
  rows: Job[]
  queued: string[]
  today: string
}
export type View = { view: ViewId; advice: string; resume: string; term: string; sort: string; page: number }
export type Notice = { text: string; confirm: string }

declare module 'claude-code' {
  interface PluginState {
    'job-panel': { board: Shaped<Board | null>; view: Shaped<View>; notice: Shaped<Notice> }
  }
}
