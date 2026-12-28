import { Alert, Button, Collapse, Group, List, Text } from '@mantine/core'
import { useDisclosure } from '@mantine/hooks'

import type { Report } from './api'
import { describeMetric } from './labels'

interface Props {
  report: Report
  ruleNames: Record<string, string>
}

export function RuleSummary({ report, ruleNames }: Props) {
  const [opened, { toggle }] = useDisclosure(false)
  const missed = report.metrics.filter(({ kind, met }) => kind === 'soft' && !met)
  const hasDetails = report.violations.length + missed.length + report.warnings.length > 0
  const name = (ruleId: string) => ruleNames[ruleId] ?? ruleId

  return (
    <Alert color={report.valid ? 'green' : 'red'} variant="light" p="sm">
      <Group justify="space-between">
        <Text size="sm">
          <b>{report.valid ? 'Plan nie łamie żadnej reguły.' : `Plan łamie reguły. Liczba naruszeń: ${report.violations.length}.`}</b>
          {missed.length > 0 && ` Niespełnione cele wygody: ${missed.length}.`}
        </Text>
        {hasDetails && (
          <Button size="compact-sm" variant="subtle" onClick={toggle} aria-expanded={opened}>
            {opened ? 'Ukryj szczegóły' : 'Pokaż szczegóły'}
          </Button>
        )}
      </Group>
      <Collapse expanded={opened}>
        <List size="sm" mt="xs">
          {report.violations.map(({ ruleId, message }, index) => (
            <List.Item key={`${ruleId}-${index}`}>
              {name(ruleId)}: {message}
            </List.Item>
          ))}
          {missed.map((metric) => (
            <List.Item key={metric.ruleId}>
              {name(metric.ruleId)}: {describeMetric(metric)}
            </List.Item>
          ))}
          {report.warnings.map((warning) => (
            <List.Item key={warning}>{warning}</List.Item>
          ))}
        </List>
      </Collapse>
    </Alert>
  )
}
