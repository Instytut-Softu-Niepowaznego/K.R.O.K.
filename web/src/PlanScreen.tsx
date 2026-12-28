import { Badge, Group, SegmentedControl, Select, Stack, Text } from '@mantine/core'
import { useMemo, useState } from 'react'

import type { Form, Meeting, PlanView, Report } from './api'
import { FORMS } from './labels'
import { MeetingDetails } from './MeetingDetails'
import { RuleSummary } from './RuleSummary'
import { type HourRange, WeekCalendar } from './WeekCalendar'

type Perspective = 'group' | 'lecturer' | 'room'

const PERSPECTIVES: { value: Perspective; label: string }[] = [
  { value: 'group', label: 'Grupa' },
  { value: 'lecturer', label: 'Prowadzący' },
  { value: 'room', label: 'Sala' },
]

const byLabel = (a: { label: string }, b: { label: string }) => a.label.localeCompare(b.label, 'pl', { numeric: true })

function groupOptions(view: PlanView) {
  const programs = [...new Set(view.groups.map(({ program }) => program))]
  return programs.map((program) => ({
    group: program,
    items: view.groups.filter((g) => g.program === program).map(({ id, label }) => ({ value: id, label })),
  }))
}

function options(view: PlanView, perspective: Perspective) {
  if (perspective === 'group') return groupOptions(view)
  if (perspective === 'lecturer') return view.lecturers.map(({ id, name }) => ({ value: id, label: name })).sort(byLabel)
  return view.rooms.map(({ id, building }) => ({ value: id, label: `${id} (${building})` })).sort(byLabel)
}

function firstChoices(view: PlanView): Record<Perspective, string | null> {
  return {
    group: view.groups.find(({ isLeaf }) => isLeaf)?.id ?? null,
    lecturer: [...view.lecturers].sort((a, b) => a.name.localeCompare(b.name, 'pl'))[0]?.id ?? null,
    room: view.rooms[0]?.id ?? null,
  }
}

function belongsTo(view: PlanView, perspective: Perspective, chosen: string | null): (meeting: Meeting) => boolean {
  if (perspective === 'lecturer') return ({ lecturerId }) => lecturerId === chosen
  if (perspective === 'room') return ({ roomId }) => roomId === chosen
  const visible = new Set(view.groups.find(({ id }) => id === chosen)?.withAncestors)
  return ({ groupId }) => visible.has(groupId)
}

function hourRange(meetings: Meeting[]): HourRange {
  const hour = (time: string) => Number(time.slice(0, 2))
  return {
    from: Math.min(8, ...meetings.map(({ start }) => hour(start))),
    to: Math.max(15, ...meetings.map(({ end }) => hour(end) + 1)),
  }
}

export function PlanScreen({ view, report }: { view: PlanView; report: Report }) {
  const [perspective, setPerspective] = useState<Perspective>('group')
  const [choices, setChoices] = useState(() => firstChoices(view))
  const [week, setWeek] = useState<'A' | 'B'>('A')
  const [selected, setSelected] = useState<Meeting | null>(null)

  const data = useMemo(() => options(view, perspective), [view, perspective])
  const hours = useMemo(() => hourRange(view.meetings), [view])
  const forms = useMemo(() => [...new Set(view.meetings.map(({ form }) => form))].sort(), [view])
  const hasWeeks = view.meetings.some(({ parity }) => parity !== 'every')
  const chosen = choices[perspective]
  const isVisible = belongsTo(view, perspective, chosen)
  const meetings = view.meetings.filter((m) => isVisible(m) && (m.parity === 'every' || m.parity === week))

  const lecturers = useMemo(() => new Map(view.lecturers.map(({ id, name }) => [id, name])), [view])
  const groups = useMemo(() => new Map(view.groups.map(({ id, label }) => [id, label])), [view])
  const describe = ({ roomId, lecturerId, groupId }: Meeting) =>
    ({
      group: `${roomId}, ${lecturers.get(lecturerId)}`,
      lecturer: `${roomId}, ${groups.get(groupId)}`,
      room: `${lecturers.get(lecturerId)}, ${groups.get(groupId)}`,
    })[perspective]

  return (
    <Stack gap="md">
      <RuleSummary report={report} ruleNames={view.ruleNames} />
      <Group justify="space-between">
        <Group>
          <SegmentedControl aria-label="Czyj plan pokazać" data={PERSPECTIVES} value={perspective} onChange={setPerspective} />
          <Select
            aria-label={PERSPECTIVES.find(({ value }) => value === perspective)!.label}
            data={data}
            value={chosen}
            onChange={(id) => id && setChoices({ ...choices, [perspective]: id })}
            searchable
            allowDeselect={false}
            nothingFoundMessage="Brak wyników"
            w={300}
          />
          {hasWeeks && (
            <SegmentedControl
              aria-label="Tydzień"
              data={[
                { value: 'A', label: 'Tydzień A' },
                { value: 'B', label: 'Tydzień B' },
              ]}
              value={week}
              onChange={setWeek}
            />
          )}
        </Group>
        <Legend forms={forms} />
      </Group>
      {meetings.length === 0 && <Text c="dimmed">W tym tygodniu nie ma zajęć.</Text>}
      <WeekCalendar meetings={meetings} hours={hours} describe={describe} onSelect={setSelected} />
      <MeetingDetails view={view} meeting={selected} onClose={() => setSelected(null)} />
    </Stack>
  )
}

function Legend({ forms }: { forms: Form[] }) {
  return (
    <Group gap="xs">
      {forms.map((form) => (
        <Badge key={form} color={FORMS[form].color} variant="light">
          {FORMS[form].label}
        </Badge>
      ))}
    </Group>
  )
}
