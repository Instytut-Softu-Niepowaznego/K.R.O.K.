export type Form = 'W' | 'C' | 'L' | 'P'
export type Parity = 'every' | 'A' | 'B'
export type Day = 'Pn' | 'Wt' | 'Śr' | 'Cz' | 'Pt' | 'So' | 'Nd'

export interface Meeting {
  id: string
  subject: string
  form: Form
  groupId: string
  lecturerId: string
  roomId: string
  day: Day
  start: string
  end: string
  units: number
  parity: Parity
}

export interface Group {
  id: string
  label: string
  program: string
  size: number
  isLeaf: boolean
  withAncestors: string[]
}

export interface Lecturer {
  id: string
  name: string
}

export interface Room {
  id: string
  building: string
  capacity: number
}

export interface Metric {
  ruleId: string
  kind: 'hard' | 'soft'
  value: number
  unit: string
  met: boolean
}

export interface Report {
  valid: boolean
  metrics: Metric[]
  violations: { ruleId: string; message: string }[]
  warnings: string[]
}

export interface PlanView {
  result: {
    status: 'optimal' | 'feasible' | 'infeasible' | 'unknown'
    reasons: { ruleId: string; message: string }[]
  }
  report: Report | null
  ruleNames: Record<string, string>
  meetings: Meeting[]
  groups: Group[]
  lecturers: Lecturer[]
  rooms: Room[]
}

export async function fetchPlan(signal: AbortSignal): Promise<PlanView> {
  const response = await fetch('/api/plan', { signal })
  if (!response.ok) throw new Error(`Serwer odpowiedział kodem ${response.status}`)
  return response.json()
}
