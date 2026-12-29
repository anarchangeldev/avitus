// Cesta časem: od hlavní osoby (nebo diváka) po předcích zpět. Jen výpočty nad daty vydání, ať jdou zkoušet bez
// sestavení. Co v datech není, to se tu nedomýšlí: chybějící rok je „před rokem dítěte“, nebo žádný.
import type { Certainty, FactRow, MediaView, Milestone, PersonPage, RecordView, Sex, Slot } from '../generated/site-data';
import { generationOf } from './card.ts';
import { fold } from './format.ts';
import { NOWHERE, placesOf, type Places, type ToMap } from './journey-map.ts';

export interface Event {
  date: string;
  place: string;
}

export interface Sign {
  label: string;
  text: string;
}

export interface Quote {
  record: string;
  title: string;
  date: string;
  /** Sloupce matriky, jak jdou v zápisu za sebou. */
  cells: string[];
  czech: string;
  written: string;
  /** Zápis pokračuje před úryvkem a za ním. */
  before: boolean;
  after: boolean;
}

/** Jedno zastavení: všechno, co scéna o člověku ukáže. Holý text, do stránky jen přes `escapeHtml`. */
export interface Stop {
  id: string;
  name: string;
  sex: Sex;
  years: string;
  year: number | null;
  approx: boolean;
  born: Event | null;
  died: Event | null;
  places: Places;
  trade: string;
  signs: Sign[];
  quote: Quote | null;
  picture: MediaView | null;
}

export type Stops = ReadonlyMap<string, Stop>;

const MOST_PRA = 4; // od pátého „pra“ se říká generace, stejně jako v aplikaci (queries/kinship.py)

/** Slovo pro předka na daném místě; kořen žádné nemá. */
export function ancestorWord(number: number, sex: Sex): string {
  const generation = generationOf(number);
  if (generation === 0) return '';
  const inGeneration = `v${generation === 2 || generation === 3 || generation === 4 ? 'e' : ''} ${generation}. generaci`;
  if (sex === 'U') return `předek ${inGeneration}`;
  if (generation === 1) return sex === 'M' ? 'otec' : 'matka';
  const pra = generation - 2;
  if (pra > MOST_PRA) return `${sex === 'M' ? 'předek' : 'předkyně'} ${inGeneration}`;
  return 'pra'.repeat(pra) + (sex === 'M' ? 'dědeček' : 'babička');
}

/** Od kořene k místu `number`; prázdná, když cestou někdo chybí. */
export function pathTo(slots: Slot[], number: number): Slot[] {
  const byNumber = new Map(slots.map((slot) => [slot.number, slot]));
  const path: Slot[] = [];
  for (let at = number; at >= 1; at = Math.floor(at / 2)) {
    const slot = byNumber.get(at);
    if (!slot) return [];
    path.unshift(slot);
  }
  return path;
}

const stopAt = (slot: Slot, stops: Stops): Stop | undefined => (slot.person.id ? stops.get(slot.person.id) : undefined);

/** Napřed nejstarší rok narození, bez roku nejvzdálenější generace, pak otcova strana. */
function older(stops: Stops): (a: Slot, b: Slot) => number {
  const year = (slot: Slot) => stopAt(slot, stops)?.year ?? Infinity;
  return (a, b) => {
    const [first, second] = [year(a), year(b)];
    if (first !== second) return first - second;
    return generationOf(b.number) - generationOf(a.number) || a.number - b.number;
  };
}

export function oldestOf(slots: Slot[], stops: Stops): number | null {
  return slots.filter((slot) => stopAt(slot, stops)).sort(older(stops))[0]?.number ?? null;
}

const isAbove = (number: number, base: number): boolean =>
  number >= base && Math.floor(number / 2 ** (generationOf(number) - generationOf(base))) === base;

/** Kam až jde větev, která vede přes `number`. */
export function continueFrom(slots: Slot[], stops: Stops, number: number): number {
  const above = slots.filter((slot) => isAbove(slot.number, number));
  const last = Math.max(...above.map((slot) => generationOf(slot.number)));
  return above.filter((slot) => generationOf(slot.number) === last).sort(older(stops))[0]?.number ?? number;
}

export interface Branch {
  line: string;
  number: number;
  year: number | null;
}

/** Jedna cesta za každý rod: k nejstaršímu, o kom je co říct. */
export function branches(slots: Slot[], stops: Stops): Branch[] {
  const lines = new Map<string, Slot[]>();
  for (const slot of slots) {
    if (slot.line && stopAt(slot, stops)) lines.set(slot.line, [...(lines.get(slot.line) ?? []), slot]);
  }
  return [...lines]
    .map(([line, members]) => ({ line, slot: members.sort(older(stops))[0]! }))
    .sort((a, b) => older(stops)(a.slot, b.slot))
    .map(({ line, slot }) => ({ line, number: slot.number, year: stopAt(slot, stops)?.year ?? null }));
}

// ---------------------------------------------------------------- co se o člověku řekne

const ENTITY: Record<string, string> = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&#x27;': "'" };

const plain = (html: string): string =>
  html.replace(/<\/p>\s*<p>/g, ' ').replace(/<[^>]*>/g, '').replace(/&(?:amp|lt|gt|quot|#39|#x27);/g, (found) => ENTITY[found]!)
    .replace(/\s+/g, ' ').trim();

const eventOf = (facts: FactRow[], ...kinds: FactRow['kind'][]): Event | null => {
  const found = kinds.flatMap((kind) => facts.filter((fact) => fact.kind === kind)).find((fact) => fact.date || fact.place);
  return found ? { date: found.date, place: found.place } : null;
};

function bornIn(facts: FactRow[]): { year: number | null; approx: boolean } {
  for (const kind of ['birth', 'baptism'] as const) {
    const date = facts.find((fact) => fact.kind === kind && /\d{4}/.test(fact.date))?.date;
    if (date) return { year: Number(date.match(/\d{4}/)![0]), approx: !/^[\d. ]+$/.test(date) };
  }
  return { year: null, approx: false };
}

export function tradeOf(facts: FactRow[]): string {
  const trades = facts.filter((fact) => fact.kind === 'occupation').map((fact) => plain(fact.text)).filter(Boolean)
    .map((text) => ({ text, short: text.split(/\s+v[e]?\s|\s*[(;,:]/)[0]!.trim() })).filter(({ short }) => short);
  return (trades.find(({ short, text }) => !short.includes('?') && !text.startsWith(`${short} (?)`)) ?? trades[0])?.short ?? '';
}

const SIGNS: readonly FactRow['kind'][] = ['occupation', 'residence', 'military_service', 'rank', 'title', 'origin', 'domicile', 'property'];

/** Další řádky ze života, od každého druhu jeden. */
export function signs(facts: FactRow[]): Sign[] {
  return SIGNS.map((kind) => facts.find((fact) => fact.kind === kind && (fact.text || fact.place)))
    .filter((fact) => fact !== undefined).slice(0, 3)
    .map((fact) => ({ label: fact.label, text: [fact.date, plain(fact.text) || fact.place].filter(Boolean).join(' · ') }));
}

const OWN_ROLES = ['dítě', 'zemřelý', 'zemřelá', 'ženich', 'nevěsta'];
const rank = (role: string): number => (OWN_ROLES.includes(role) ? OWN_ROLES.indexOf(role) : OWN_ROLES.length);
const parts = (text: string): string[] => text.split('||').map((part) => part.trim());

/** Část přepisu, kde je člověk zapsaný. Překlad jen tehdy, když mu odpovídá po částech. */
export function quoteOf(page: PersonPage, records: ReadonlyMap<string, RecordView>): Quote | null {
  const found = sureMentions(page).map((mention) => ({ mention, record: records.get(mention.record) }))
    .filter(({ record }) => record?.original)
    .sort((a, b) => rank(a.mention.role) - rank(b.mention.role))[0];
  if (!found) return null;
  const record = found.record!;
  const words = fold(found.mention.as_written).split(/[^\p{L}]+/u).filter((word) => word.length > 2);
  const originals = parts(record.original);
  const score = (part: string) => words.filter((word) => fold(part).includes(word)).length;
  const best = originals.reduce((top, part, i) => (score(part) > score(originals[top]!) ? i : top), 0);
  const translated = parts(record.czech);
  return {
    record: record.id,
    title: record.title,
    date: record.date,
    cells: originals[best]!.split('|').map((cell) => cell.trim()).filter(Boolean),
    czech: translated.length === originals.length && originals.length > 1 ? translated[best]!.replace(/\s*\|\s*/g, ', ') : '',
    written: found.mention.as_written,
    before: best > 0,
    after: best < originals.length - 1,
  };
}

const PICTURES: readonly MediaView['kind'][] = ['photo', 'crop', 'frame', 'scan', 'document'];

/** Na scéně stojí snímek i přepis jako doklad, proto jen ze zápisů, které jsou o něm doložené; pravděpodobné uvádí karta. */
const sureMentions = (page: PersonPage) => page.mentions.filter((mention) => mention.certainty === 'documented');

function pictureOf(page: PersonPage, records: ReadonlyMap<string, RecordView>, media: MediaView[]): MediaView | null {
  const ids = new Set([...page.media, ...sureMentions(page).flatMap((mention) => records.get(mention.record)?.media ?? [])]);
  const own = media.filter((medium) => ids.has(medium.id) && medium.side !== 'back' && medium.width > 0);
  return PICTURES.map((kind) => own.find((medium) => medium.kind === kind)).find((medium) => medium !== undefined) ?? null;
}

export function stopOf(page: PersonPage, records: ReadonlyMap<string, RecordView>, media: MediaView[], toMap: ToMap | null = null): Stop {
  const facts = page.living ? [] : page.facts;
  return {
    id: page.id,
    name: page.name,
    sex: page.sex,
    years: page.living ? '' : page.years,
    ...bornIn(facts),
    born: eventOf(facts, 'birth', 'baptism'),
    died: eventOf(facts, 'death', 'burial'),
    places: toMap ? placesOf(facts, toMap) : NOWHERE,
    trade: tradeOf(facts),
    signs: signs(facts),
    quote: page.living ? null : quoteOf(page, records),
    picture: page.living ? null : pictureOf(page, records, media),
  };
}

interface KnownYear { word: '' | 'asi' | 'před' | 'po'; year: number }

/** Narození a úmrtí z hotového řetězce let: „před 1801–1870“, „* asi 1855“, „1888–po 1945“, „† 1743“. */
function yearsOf(years: string): { born: KnownYear | null; died: KnownYear | null } {
  const read = (text = ''): KnownYear | null => {
    const found = text.match(/^(?:(asi|před|po) )?(\d{4})$/);
    return found && { word: (found[1] ?? '') as KnownYear['word'], year: Number(found[2]) };
  };
  if (years.startsWith('† ')) return { born: null, died: read(years.slice(2)) };
  const [born, died] = years.replace(/^\* /, '').split('–');
  return { born: read(born), died: read(died) };
}

/** Pro krátký výčet cesty stačí roky u jména; osobní soubor diváka nic víc nemá. */
export function stopsFromSlots(slots: Slot[], approx: ReadonlySet<string> = new Set()): Map<string, Stop> {
  const stops = new Map<string, Stop>();
  for (const { person } of slots) {
    if (!person.id || person.living) continue;
    const { born } = yearsOf(person.years);
    stops.set(person.id, {
      id: person.id, name: person.name, sex: 'U', years: person.years, year: born?.year ?? null,
      approx: approx.has(person.id) || !!born?.word, born: null, died: null, places: NOWHERE, trade: '', signs: [], quote: null, picture: null,
    });
  }
  return stops;
}

// ---------------------------------------------------------------- čas

export interface Mark {
  value: number | null;
  prefix: '' | 'asi' | 'před';
}

/** Rok ke každému zastavení (od nejmladšího). Kdo rok nemá, narodil se jistě dřív než jeho dítě. */
export function timeline(path: (Stop | undefined)[]): Mark[] {
  let last: number | null = null;
  return path.map((stop) => {
    if (stop?.year) {
      last = stop.year;
      return { value: stop.year, prefix: stop.approx ? 'asi' : '' };
    }
    return { value: last, prefix: last === null ? '' : 'před' };
  });
}

/** Milníky z kalendáře dějin; o předcích neříkají nic. Větší `weight` se ukáže dřív, když jich je na mezeru moc. */
export function epochsBetween(history: Milestone[], later: number | null, earlier: number | null): Milestone[] {
  if (later === null || earlier === null) return [];
  return history.filter((epoch) => epoch.year < later && epoch.year > earlier)
    .sort((a, b) => b.weight - a.weight).slice(0, 3).sort((a, b) => b.year - a.year);
}

export interface Alive {
  stop: Stop;
  age: number;
  about: '' | 'asi ' | 'nejméně ';
}

/** Kdo z předků v tom roce doloženě žil, od nejmladšího. Neznámé úmrtí se neodhaduje: rozhodne až později narozené
 *  dítě, a bez něj se člověk vynechá. Nápad i ukázka: panpropiska-svg, https://github.com/anarchangeldev/avitus/issues/1 */
export function aliveIn(year: number, slots: Slot[], stops: Stops): Alive[] {
  const lives = new Map(slots.flatMap((slot) => {
    const stop = slot.person.living || !slot.person.id ? undefined : stops.get(slot.person.id);
    const { born, died } = yearsOf(stop?.years ?? '');
    return stop && born ? [[slot.number, { stop, born, died }] as const] : [];
  }));
  const alive = new Map<string, Alive>();
  for (const [number, { stop, born, died }] of lives) {
    const child = lives.get(number >> 1)?.born;
    const wasBorn = born.word !== 'po' && born.year < year;
    const childCame = !!child && child.word !== 'před' && child.year > year;
    const lived = died?.word === 'po' ? died.year >= year || childCame : died && died.word !== 'před' ? died.year > year : childCame;
    if (wasBorn && lived) {
      alive.set(stop.id, { stop, age: year - born.year, about: born.word === 'před' ? 'nejméně ' : born.word ? 'asi ' : '' });
    }
  }
  return [...alive.values()].sort((a, b) => a.age - b.age);
}

/** Rok na počítadle podle polohy na stránce: ve scéně stojí, mezi scénami běží. */
export function yearAt(scenes: { top: number; bottom: number; year: number | null }[], position: number): number | null {
  let shown: number | null = null;
  for (const [i, scene] of scenes.entries()) {
    if (position < scene.top && i > 0) {
      const from = scenes[i - 1]!;
      if (scene.year === null || shown === null) return shown;
      const done = (position - from.bottom) / (scene.top - from.bottom);
      return Math.round(shown + (scene.year - shown) * done);
    }
    shown = scene.year ?? shown;
    if (position <= scene.bottom) return shown;
  }
  return shown;
}

export const isUncertain = (certainty: Certainty): boolean => certainty === 'disputed' || certainty === 'disproved';
