import type { Day, Form, Metric, Parity } from './api'

export const FORMS: Record<Form, { label: string; color: string }> = {
  W: { label: 'Wykład', color: 'blue' },
  C: { label: 'Ćwiczenia', color: 'teal' },
  L: { label: 'Laboratorium', color: 'orange' },
  P: { label: 'Projekt', color: 'grape' },
}

export const DAY_NAMES: Record<Day, string> = {
  Pn: 'poniedziałek',
  Wt: 'wtorek',
  Śr: 'środa',
  Cz: 'czwartek',
  Pt: 'piątek',
  So: 'sobota',
  Nd: 'niedziela',
}

export const PARITY_NAMES: Record<Parity, string> = {
  every: 'co tydzień',
  A: 'tylko w tygodniu A',
  B: 'tylko w tygodniu B',
}

const METRIC_TEXTS: Record<string, (value: string) => string> = {
  'okienka-studentow': (value) => `okienka wszystkich grup trwają razem ${value} min w tygodniu`,
  'najdluzsze-okienko': (value) => `liczba długich okienek w tygodniu: ${value}`,
  'przejscia-miedzy-budynkami': (value) => `liczba zmian budynku w tygodniu: ${value}`,
  'budynek-macierzysty': (value) => `poza budynkiem macierzystym prowadzących odbywa się ${value} godz. lekcyjnych w tygodniu`,
  'rownomierny-rozklad': (value) =>
    `różnice między najbardziej i najmniej zajętym dniem, dodane dla wszystkich grup: ${value} godz. lekcyjnych`,
  'pozne-zajecia': (value) => `późne zajęcia trwają razem ${value} min w tygodniu`,
  'stabilnosc-planu': (value) => `liczba zmienionych zajęć: ${value}`,
}

export function describeMetric({ ruleId, value, unit }: Metric): string {
  const number = value.toLocaleString('pl-PL', { maximumFractionDigits: 1 })
  return METRIC_TEXTS[ruleId]?.(number) ?? `${number} (${unit})`
}
