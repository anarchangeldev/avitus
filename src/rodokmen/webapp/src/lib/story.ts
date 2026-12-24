// Vyprávění na mapě: z událostí předků zastávky filmu a přesuny jednoho života. Jen to, co je v datech.
import type { MapEvent, Sex } from '../generated/site-data';
import type { MapLine } from './map.ts';

export interface StoryEvent extends MapEvent {
  sex: Sex;
}

export type Season = 'spring' | 'summer' | 'autumn' | 'winter';

export interface Stop {
  at: number | null; // pořadí v places; null = polohu neznáme
  place: string;
  events: StoryEvent[];
}

export interface Story {
  key: string; // 'all', nebo rod
  label: string;
  stops: Stop[];
}

/** Přesun: dvě po sobě jdoucí místa jednoho života. Kudy se šlo, nikdo neví. */
export interface Move {
  person: MapEvent['person'];
  line: string | null;
  from: number;
  to: number;
}

/** Kdo všechno u události byl: u svatby oba, jinak ten jeden. */
const peopleOf = ({ person, line, partner }: MapEvent) => [{ person, line }, ...(partner ? [partner] : [])];

export const isOfLine = (event: MapEvent, line: string): boolean => peopleOf(event).some((one) => one.line === line);

const FITS = 3; // tolik událostí se vejde na telefon najednou

/** Celý rod a pak rody, které byly aspoň na dvou místech. */
export function stories(events: StoryEvent[], lines: MapLine[]): Story[] {
  const known = told(events);
  const one = lines
    .map((line) => ({ key: line.id, label: line.label, stops: stops(known.filter((event) => isOfLine(event, line.id))) }))
    .filter((story) => new Set(story.stops.map((stop) => stop.at).filter((at) => at !== null)).size > 1);
  const all: Story = { key: 'all', label: 'Celý rod', stops: stops(known) };
  if (!all.stops.length) return [];
  return one.length === 1 && one[0]!.stops.length === all.stops.length ? [all] : [all, ...one];
}

function told(events: StoryEvent[]): StoryEvent[] {
  const again = (event: StoryEvent, first: MapEvent['kind']) =>
    events.some((other) => other.kind === first && other.person.id === event.person.id && other.place === event.place);
  return events
    .filter((event) => event.order !== null)
    .filter((event) => !(event.kind === 'baptism' && again(event, 'birth')) && !(event.kind === 'burial' && again(event, 'death')))
    .sort((a, b) => a.order! - b.order!);
}

function stops(events: StoryEvent[]): Stop[] {
  const found: Stop[] = [];
  for (const event of events) {
    const last = found.at(-1);
    if (last && last.at === event.at && last.place === event.place && last.events.length < FITS && sameSeason(last.events, event)) last.events.push(event);
    else found.push({ at: event.at, place: event.place, events: [event] });
  }
  return found;
}

const SEASONS: Season[] = ['winter', 'spring', 'summer', 'autumn'];

const seasonOfMonth = (month: number | null): Season | null => (month === null ? null : SEASONS[Math.floor((month % 12) / 3)]!);

/** Zastávka má jedno roční období: co se stalo v jiném, má svoji. Bez měsíce se nic nedomýšlí a přidá se kamkoli. */
const sameSeason = (events: MapEvent[], event: MapEvent): boolean => {
  const mine = seasonOfMonth(event.month);
  return mine === null || events.every((one) => one.month === null || seasonOfMonth(one.month) === mine);
};

export const seasonOf = (stop: Stop): Season | null => seasonOfMonth(stop.events.find((event) => event.month !== null)?.month ?? null);

/** Koho událost dovedla na místo: podle toho se kreslí čáry přesunů. */
export const arrivals = (stops: Stop[]): Set<string> =>
  new Set(stops.flatMap((stop) => stop.events.flatMap((event) => peopleOf(event).map(({ person }) => `${person.id}-${event.at}`))));

export function yearsOf(stop: Stop): string {
  const years = stop.events.map((event) => event.year).filter((year) => year !== null);
  if (!years.length) return 'rok neznáme';
  const [first, last] = [Math.min(...years), Math.max(...years)];
  return first === last ? String(first) : `${first}–${last}`;
}

const VERBS: Partial<Record<MapEvent['kind'], [string, string, string]>> = {
  marriage: ['se oženil', 'se vdala', '– svatba'],
  birth: ['se narodil', 'se narodila', '– narození'],
  baptism: ['byl pokřtěn', 'byla pokřtěna', '– křest'],
  death: ['zemřel', 'zemřela', '– úmrtí'],
  burial: ['je pohřben', 'je pohřbena', '– pohřeb'],
  residence: ['tu bydlel', 'tu bydlela', '– bydliště'],
  occupation: ['tu pracoval', 'tu pracovala', '– povolání'],
  origin: ['odtud pocházel', 'odtud pocházela', '– původ'],
  domicile: ['tu měl domovské právo', 'tu měla domovské právo', '– domovské právo'],
};

/** Co se stalo, za jméno; u svatby známého páru za obě jména. */
export function sentence(event: StoryEvent): string {
  if (event.kind === 'marriage' && event.partner) return 'měli svatbu';
  const [he, she, thing] = VERBS[event.kind] ?? ['– zmínka', '– zmínka', '– zmínka'];
  return event.sex === 'M' ? he : event.sex === 'F' ? she : thing;
}

const LIFE = ['birth', 'baptism', 'origin'];
const END = ['death', 'burial'];

export function moves(events: StoryEvent[]): Move[] {
  const lives = new Map<string, StoryEvent[]>();
  for (const event of events) for (const { person, line } of peopleOf(event)) {
    if (person.id !== null) lives.set(person.id, [...(lives.get(person.id) ?? []), { ...event, person, line }]);
  }
  const part = (event: StoryEvent) => (LIFE.includes(event.kind) ? 0 : END.includes(event.kind) ? 2 : 1);
  const found: Move[] = [];
  for (const life of lives.values()) {
    const path = [...life].sort((a, b) => part(a) - part(b) || (a.year ?? 0) - (b.year ?? 0));
    path.forEach((event, i) => {
      const before = path[i - 1];
      if (before && before.at !== null && event.at !== null && before.at !== event.at) {
        found.push({ person: event.person, line: event.line, from: before.at, to: event.at });
      }
    });
  }
  return found;
}
