// Výpočty pro kartu osoby, rodinu a rod. Jen nad předanými daty, ať jdou zkoušet bez sestavení.
import type { FactRow, MediaView, PersonLink, PersonPage, SiteData, Slot } from '../generated/site-data';

export interface CardFact extends FactRow {
  missing: boolean;
}

const unknown = (kind: FactRow['kind'], label: string): CardFact =>
  ({ kind, label, date: '', place: '', text: '', sources: [], others: [], spot: null, missing: true });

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

/** Odkud rod byl: domovská obec a původ patří hned pod jméno, v dlouhé kartě by zapadly. */
export function rootsOf(facts: FactRow[]): FactRow[] {
  const roots = facts.filter((fact) => fact.place && (fact.kind === 'domicile' || fact.kind === 'origin'));
  return roots.filter((fact, i) => roots.findIndex((other) => other.place === fact.place) === i);
}

/** Popis, který jen opakuje název řádku a místo („domovská obec Lhota“ u obce Lhota), nic nepřidá. */
export function textBeyond({ label, place, text }: Pick<FactRow, 'label' | 'place' | 'text'>): string {
  const said = text.replace(/<\/?p>/g, '').trim().toLowerCase();
  return place && [place, `${label} ${place}`].some((known) => known.toLowerCase() === said) ? '' : text;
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

/** Malé portréty mrtvých do řeky času, jen ve vydání „vše“. */
export function riverPhotos({ edition, persons, media }: Pick<SiteData, 'edition' | 'persons' | 'media'>): Record<string, string> {
  if (edition !== 'vse') return {};
  return Object.fromEntries(persons.filter((person) => !person.living).flatMap((person) => {
    const thumb = portraitOf(person.media, media)?.thumb;
    return thumb ? [[person.id, thumb]] : [];
  }));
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
export const unlinked = (html: string): string => html
  .replace(/<a href="\/osoba\/(os-\d+)\/">(.*?)<\/a>/g, '<span data-os="$1">$2</span>')
  .replace(/<\/?a\b[^>]*>/g, '');

export interface LifeEvent {
  year: number;
  label: string;
  /** Věk osoby v tom roce; null bez známého roku narození. */
  age: number | null;
  child: PersonLink | null;
  partner: PersonLink | null;
}

const yearOf = (text: string): number | null => Number(text.match(/\b1\d{3}\b|\b20\d{2}\b/)?.[0]) || null;
/** Rok narození z „1740–1820“ nebo „* 1703“; „asi“, „před“, „po“ ani samotné úmrtí nestačí. */
const bornIn = (years: string): number | null => Number(years.match(/^(?:\*\s*)?(\d{4})(?!\d)/)?.[1]) || null;

/** Život po letech: narození, svatby, děti, úmrtí. Prázdný, když by neřekl víc než řádky faktů. */
export function lifeline(page: Pick<PersonPage, 'facts' | 'couples' | 'years' | 'sex'>): LifeEvent[] {
  const born = bornIn(page.years);
  const at = (year: number | null, label: string, who: Partial<Pick<LifeEvent, 'child' | 'partner'>> = {}): LifeEvent[] =>
    (year ? [{ year, label, age: born && year > born ? year - born : null, child: null, partner: null, ...who }] : []);
  const children = page.couples.flatMap((couple) => couple.children)
    .filter((child) => !child.living)
    .flatMap((child) => at(bornIn(child.years), 'narodilo se dítě', { child }));
  const weddings = page.couples.flatMap((couple) =>
    (couple.marriage && !couple.partner?.living ? at(yearOf(couple.marriage), 'svatba', { partner: couple.partner }) : []));
  if (children.length + weddings.length < 2) return [];
  const death = page.facts.find((fact) => fact.kind === 'death' || fact.kind === 'burial');
  const exactDeath = death && !/před|po |mezi|asi/.test(death.date) ? yearOf(death.date) : null;
  return [
    ...at(born, 'narození'),
    ...[...weddings, ...children].sort((a, b) => a.year - b.year),
    ...at(exactDeath, 'úmrtí'),
  ];
}
