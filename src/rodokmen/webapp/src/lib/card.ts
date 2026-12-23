// Výpočty pro kartu osoby, rodinu a rod. Jen nad předanými daty, ať jdou zkoušet bez sestavení.
import type { FactRow, MediaView, Slot } from '../generated/site-data';

export interface CardFact extends FactRow {
  missing: boolean;
}

const unknown = (kind: FactRow['kind'], label: string): CardFact =>
  ({ kind, label, date: '', place: '', text: '', sources: [], others: [], missing: true });

/** U zemřelého předka vždy řádek Narození a Úmrtí: chybějící údaj zatím nevíme, neztratil se. */
export function withMissing(facts: FactRow[], deadAncestor: boolean): CardFact[] {
  const rows = facts.map((fact) => ({ ...fact, missing: false }));
  if (!deadAncestor || rows.length === 0) return rows;
  const has = (...kinds: FactRow['kind'][]) => rows.some((row) => kinds.includes(row.kind));
  return [
    ...(has('birth', 'baptism') ? [] : [unknown('birth', 'Narození')]),
    ...rows,
    ...(has('death', 'burial') ? [] : [unknown('death', 'Úmrtí')]),
  ];
}

/** Generace podle Kekulého čísla: 1 = 0, rodiče 1… */
export const generationOf = (number: number): number => Math.floor(Math.log2(number));

export const generationName = (generation: number): string =>
  ['výchozí osoba', 'rodiče', 'prarodiče', 'praprarodiče'][generation]
  ?? `${generation}. generace (${'pra'.repeat(generation - 1)}rodiče)`;

/** Cesta od hlavní osoby k nejbližšímu místu osoby v jejích předcích; prázdná, není-li předkem. */
export function pathToRoot(ancestors: Slot[], id: string): Slot[] {
  const byNumber = new Map(ancestors.map((slot) => [slot.number, slot]));
  const found = ancestors.filter((slot) => slot.person.id === id).sort((a, b) => a.number - b.number)[0];
  const path: Slot[] = [];
  for (let number = found?.number ?? 0; number >= 1; number = Math.floor(number / 2)) {
    const slot = byNumber.get(number);
    if (slot) path.unshift(slot);
  }
  return path;
}

export function lineGenerations(members: Slot[]): { generation: number; members: Slot[] }[] {
  const seen = new Set<string>();
  const groups = new Map<number, Slot[]>();
  for (const slot of [...members].sort((a, b) => a.number - b.number)) {
    const key = slot.person.id ?? `#${slot.number}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const generation = generationOf(slot.number);
    groups.set(generation, [...(groups.get(generation) ?? []), slot]);
  }
  return [...groups].map(([generation, found]) => ({ generation, members: found }));
}

/** Portrét ke jménu: první z médií osoby. Ostatní zůstávají v dokumentech. */
export function portraitOf(ids: string[], media: MediaView[]): MediaView | undefined {
  const portraits = new Map(media.filter((medium) => medium.kind === 'portrait' && medium.thumb).map((medium) => [medium.id, medium]));
  return ids.map((id) => portraits.get(id)).find((medium) => medium !== undefined);
}

/** Média v daném pořadí; rub zůstává u líce, který je před ním. */
export function mediaGroups(ids: string[], media: MediaView[]): MediaView[][] {
  const byId = new Map(media.map((medium) => [medium.id, medium]));
  const groups: MediaView[][] = [];
  for (const id of ids) {
    const medium = byId.get(id);
    if (!medium) continue;
    const previous = groups.at(-1);
    if (medium.side === 'back' && previous?.length === 1 && previous[0]!.side === 'front') previous.push(medium);
    else groups.push([medium]);
  }
  return groups;
}

/** Číslo k řazení z českých dat: „12. 5. 1811“, „2. 1916“, „asi 1890“; bez roku na konec. */
function dateKey(date: string): number {
  const year = date.match(/\d{4}/)?.[0];
  if (!year) return 99999999;
  const parts = date.slice(0, date.indexOf(year)).match(/\d+/g) ?? [];
  const [day, month] = parts.length >= 2 ? [parts.at(-2)!, parts.at(-1)!] : ['0', parts[0] ?? '0'];
  return Number(year) * 10000 + Number(month) * 100 + Number(day);
}

export const byDate = (a: string, b: string): number => dateKey(a) - dateKey(b);

/** Html bez odkazů, na místa, kde je celý kus sám odkazem. */
export const unlinked = (html: string): string => html.replace(/<\/?a\b[^>]*>/g, '');
