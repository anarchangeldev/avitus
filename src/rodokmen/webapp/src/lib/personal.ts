// Co z osobního souboru může tohle vydání ukázat. Soubor může být starší než web, proto se ověřuje.
import type { Slot } from '../generated/site-data';
import type { Personal } from './viewer.ts';

const isSlot = (value: unknown): value is Slot => {
  const slot = value as Partial<Slot> | null;
  return typeof slot?.number === 'number' && slot.number >= 1 && typeof slot.person?.name === 'string'
    && typeof slot.person.years === 'string';
};

/** Vlastní předci diváka; `null` = ukaž obecnou podobu (chybí, je prázdný, nebo vede na osobu, kterou vydání nemá). */
export function ownAncestors(personal: Personal | null, known: ReadonlySet<string>): Slot[] | null {
  const slots: unknown[] = personal?.ancestors ?? [];
  if (!slots.length || !slots.every(isSlot)) return null;
  return slots.every((slot) => slot.person.id === null || known.has(slot.person.id)) ? slots : null;
}

export const ancestorIds = (slots: Slot[]): Set<string> =>
  new Set(slots.map((slot) => slot.person.id).filter((id) => id !== null));
