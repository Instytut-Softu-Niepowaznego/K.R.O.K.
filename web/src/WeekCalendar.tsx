import { Stack, Text } from '@mantine/core'
import { type ScheduleEventData, WeekView } from '@mantine/schedule'

import type { Day, Meeting } from './api'
import { FORMS } from './labels'

const REFERENCE_WEEK: Record<Day, string> = {
  Pn: '2024-01-01',
  Wt: '2024-01-02',
  Śr: '2024-01-03',
  Cz: '2024-01-04',
  Pt: '2024-01-05',
  So: '2024-01-06',
  Nd: '2024-01-07',
}

export interface HourRange {
  from: number
  to: number
}

interface Props {
  meetings: Meeting[]
  hours: HourRange
  describe: (meeting: Meeting) => string
  onSelect: (meeting: Meeting) => void
}

const fullHour = (hour: number) => (hour >= 24 ? '23:59:59' : `${String(hour).padStart(2, '0')}:00:00`)

export function WeekCalendar({ meetings, hours, describe, onSelect }: Props) {
  const events: ScheduleEventData<{ meeting: Meeting }>[] = meetings.map((meeting) => ({
    id: meeting.id,
    title: meeting.subject,
    start: `${REFERENCE_WEEK[meeting.day]} ${meeting.start}:00`,
    end: `${REFERENCE_WEEK[meeting.day]} ${meeting.end}:00`,
    color: FORMS[meeting.form].color,
    payload: { meeting },
  }))

  return (
    <WeekView
      date={REFERENCE_WEEK.Pn}
      events={events}
      locale="pl"
      startTime={fullHour(hours.from)}
      endTime={fullHour(hours.to)}
      slotHeight={84}
      weekdayFormat="dddd"
      withWeekendDays={meetings.some(({ day }) => day === 'So' || day === 'Nd')}
      withHeader={false}
      withAllDaySlots={false}
      withWeekNumber={false}
      withCurrentTimeIndicator={false}
      styles={{
        weekView: { '--week-view-min-slot-width': '9rem' },
        weekViewDayNumber: { display: 'none' },
      }}
      onEventClick={(event) => onSelect(event.payload!.meeting)}
      renderEventBody={(event) => <MeetingBody meeting={event.payload!.meeting} description={describe(event.payload!.meeting)} />}
    />
  )
}

function MeetingBody({ meeting, description }: { meeting: Meeting; description: string }) {
  const short = meeting.units === 1
  return (
    <Stack gap={short ? 0 : 2} px={4} py={short ? 0 : 4} h="100%" style={{ overflow: 'hidden' }}>
      <Text size="xs" lh={1.2}>
        {meeting.start}–{meeting.end}
        {meeting.parity !== 'every' && `, tydzień ${meeting.parity}`}
      </Text>
      <Text size="sm" fw={600} lh={1.2} lineClamp={short ? 1 : 2}>
        {meeting.subject}
      </Text>
      <Text size="xs" lh={1.25} lineClamp={short ? 1 : 2}>
        {FORMS[meeting.form].label}, {description}
      </Text>
    </Stack>
  )
}
