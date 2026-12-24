// Co ze služby ukáže Úvod. Bez diváka nic z toho.
import { plural } from './labels.ts';
import type { Personal, Viewer } from './viewer.ts';

/** Bez oslovení je pod pozdravem vidět, který účet se dívá; nepropojený účet dostane jen „Ahoj!“. */
export function greeting(viewer: Viewer | null): { title: string; note: string | null } | null {
  if (!viewer) return null;
  if (!viewer.has_person) return { title: 'Ahoj!', note: null };
  return viewer.salutation
    ? { title: `Ahoj, ${viewer.salutation}!`, note: null }
    : { title: 'Ahoj!', note: `Dívá se: ${viewer.name}` };
}

export type WhoState = 'none' | 'ask' | 'line' | 'waiting';

export function whoState(viewer: Viewer | null, skipped: boolean): WhoState {
  if (!viewer || viewer.has_person) return 'none';
  if (viewer.claim) return 'waiting';
  return skipped ? 'line' : 'ask';
}

/** Jen do `textContent`: text napsal člověk. */
export const waitingText = (claim: string) => `Tvoje zpráva: ‚${claim}‘. Správci webu přišla a propojí tě.`;

/** Den minulé návštěvy se počítá. Kdo je tu poprvé, dostane novinky posledního dne, kdy nějaké byly. */
export function newsSince<Item extends { date: string }>(news: Item[], previousVisit: string | null): Item[] {
  const newest = news.reduce((day, item) => (item.date > day ? item.date : day), '');
  const day = previousVisit?.slice(0, 10) ?? newest;
  return news.filter((item) => item.date >= day);
}

const NEWS: Record<string, [string, string, string]> = {
  article: ['nový příběh', 'nové příběhy', 'nových příběhů'],
  person: ['nová osoba', 'nové osoby', 'nových osob'],
  marriage: ['doložená svatba', 'doložené svatby', 'doložených svateb'],
  birth: ['doložené narození', 'doložená narození', 'doložených narození'],
  death: ['doložené úmrtí', 'doložená úmrtí', 'doložených úmrtí'],
  parents: ['člověk s nově nalezenými rodiči', 'lidé s nově nalezenými rodiči', 'lidí s nově nalezenými rodiči'],
  picture: ['člověk s novými fotkami nebo dokumenty', 'lidé s novými fotkami nebo dokumenty', 'lidí s novými fotkami nebo dokumenty'],
  house: ['nový dům na mapě', 'nové domy na mapě', 'nových domů na mapě'],
};

export const newsHeading = (kind: string, count: number) => plural(count, NEWS[kind]!);

export function pickQuestion<Question extends { id: string }>(
  personal: Personal | null, questions: Question[], answered: ReadonlySet<string>,
): Question | null {
  for (const id of personal?.questions ?? []) {
    const found = answered.has(id) ? undefined : questions.find((question) => question.id === id);
    if (found) return found;
  }
  return null;
}

/** Písmena nejdelšího slova; podle nich se nadpis zmenší, aby se slovo nelámalo. */
export function longestWord(text: string): number {
  return Math.max(1, ...text.split(/[\s-]+/).map((word) => word.length));
}
