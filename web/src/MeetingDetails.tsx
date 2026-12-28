import { Badge, Drawer, Stack, Table } from '@mantine/core'

import type { Meeting, PlanView } from './api'
import { DAY_NAMES, FORMS, PARITY_NAMES } from './labels'

interface Props {
  view: PlanView
  meeting: Meeting | null
  onClose: () => void
}

export function MeetingDetails({ view, meeting, onClose }: Props) {
  return (
    <Drawer opened={meeting !== null} onClose={onClose} position="right" title={<b>{meeting?.subject}</b>} closeButtonProps={{ 'aria-label': 'Zamknij' }}>
      {meeting && <Details view={view} meeting={meeting} />}
    </Drawer>
  )
}

function Details({ view, meeting }: { view: PlanView; meeting: Meeting }) {
  const group = view.groups.find(({ id }) => id === meeting.groupId)
  const lecturer = view.lecturers.find(({ id }) => id === meeting.lecturerId)
  const room = view.rooms.find(({ id }) => id === meeting.roomId)
  const rows = [
    ['Termin', `${DAY_NAMES[meeting.day]}, ${meeting.start}–${meeting.end}`],
    ['Powtarzanie', PARITY_NAMES[meeting.parity]],
    ['Grupa', group ? `${group.label} (${group.size} os.)` : meeting.groupId],
    ['Kierunek', group?.program ?? ''],
    ['Prowadzący', lecturer?.name ?? meeting.lecturerId],
    ['Sala', room ? `${room.id}, budynek ${room.building}, miejsc: ${room.capacity}` : meeting.roomId],
  ]
  return (
    <Stack>
      <Badge color={FORMS[meeting.form].color} variant="light" size="lg">
        {FORMS[meeting.form].label}
      </Badge>
      <Table variant="vertical">
        <Table.Tbody>
          {rows.map(([label, value]) => (
            <Table.Tr key={label}>
              <Table.Th w={120}>{label}</Table.Th>
              <Table.Td>{value}</Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Stack>
  )
}
