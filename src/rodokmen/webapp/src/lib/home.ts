// Co ze služby ukáže Úvod. Bez diváka nic z toho.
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

/** `news` jsou od nejnovějších; den minulé návštěvy se počítá. */
export function newsSince<Item extends { date: string }>(news: Item[], previousVisit: string | null): Item[] {
  if (!previousVisit) return news.slice(0, 5);
  const day = previousVisit.slice(0, 10);
  return news.filter((item) => item.date >= day);
}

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
