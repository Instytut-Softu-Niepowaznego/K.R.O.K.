import { Alert, Center, Container, List, Loader, Stack, Text, Title } from '@mantine/core'
import { useEffect, useState } from 'react'

import { fetchPlan, type PlanView } from './api'
import { PlanScreen } from './PlanScreen'

export function App() {
  const [view, setView] = useState<PlanView | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const request = new AbortController()
    fetchPlan(request.signal)
      .then(setView)
      .catch((reason: Error) => {
        if (!request.signal.aborted) setError(reason.message)
      })
    return () => request.abort()
  }, [])

  return (
    <Container fluid p="md">
      <Stack gap="md">
        <Title order={1} size="h3">
          K.R.O.K. Plan zajęć
        </Title>
        {error && (
          <Alert color="red" title="Nie udało się pobrać planu">
            {error}
          </Alert>
        )}
        {!view && !error && (
          <Center h={300}>
            <Stack align="center">
              <Loader />
              <Text>Układam plan</Text>
            </Stack>
          </Center>
        )}
        {view && (view.report ? <PlanScreen view={view} report={view.report} /> : <NoPlan result={view.result} />)}
      </Stack>
    </Container>
  )
}

function NoPlan({ result }: { result: PlanView['result'] }) {
  return (
    <Alert color="red" title={result.status === 'infeasible' ? 'Planu nie da się ułożyć' : 'Zabrakło czasu na ułożenie planu'}>
      <List size="sm">
        {result.reasons.map(({ ruleId, message }) => (
          <List.Item key={message + ruleId}>{message}</List.Item>
        ))}
      </List>
    </Alert>
  )
}
