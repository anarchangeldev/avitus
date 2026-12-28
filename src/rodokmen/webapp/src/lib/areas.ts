// Oblasti mapy: kde je předků nejvíc, kde leží další místa daleko od nich, a kam na kraj obrazu patří šipka k nim.
import type { MapPlace } from '../generated/site-data';
import { plural } from './labels.ts';

export interface Area { name: string; people: number; places: number[] } // places = pořadí v datech
export interface Box { left: number; top: number; right: number; bottom: number }
export interface Spot { x: number; y: number; angle: number } // úhel ve stupních, 0 = doprava, po směru hodin

const TOGETHER = 300; // km; co je blíž, patří k sobě
const [WIDE, HIGH] = [170, 42]; // px, které cedulka se šipkou zabere

type At = Pick<MapPlace, 'lat' | 'lon'>;

function distance(a: At, b: At): number {
  const rad = Math.PI / 180;
  const h = Math.sin(((b.lat - a.lat) * rad) / 2) ** 2
    + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(((b.lon - a.lon) * rad) / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(Math.min(1, h)));
}

function overseas({ lat, lon }: At): string | null {
  if (lon < -30) return 'Amerika';
  if (lat < 0 && lon > 100) return 'Austrálie';
  if (lat < 35 && lon < 52) return 'Afrika';
  return lon > 60 ? 'Asie' : null;
}

/** Místa rozdělená podle vzdálenosti, za mořem podle světadílu; první je oblast, kde je předků nejvíc. */
export function areasOf(places: Pick<MapPlace, 'name' | 'lat' | 'lon' | 'groups'>[]): Area[] {
  const seas = places.map(overseas);
  const people = places.map((place) => place.groups.reduce((sum, group) => sum + group.persons.length, 0));
  const left = new Set(places.keys());
  const areas: Area[] = [];
  for (const first of places.keys()) {
    if (!left.delete(first)) continue;
    const found = [first];
    for (const one of found) { // pole při procházení roste
      for (const other of left) if (seas[one] ? seas[one] === seas[other] : distance(places[one]!, places[other]!) <= TOGETHER) { left.delete(other); found.push(other); }
    }
    const biggest = found.reduce((best, one) => (people[one]! > people[best]! ? one : best));
    const { name } = places[biggest]!;
    areas.push({
      name: seas[biggest] ?? (found.length > 1 ? `${name} a okolí` : name),
      people: found.reduce((sum, one) => sum + people[one]!, 0), places: found.sort((a, b) => a - b),
    });
  }
  return areas.sort((a, b) => b.people - a.people);
}

export const areaText = ({ name, people }: Area) => (people ? `${name}: ${plural(people, ['člověk', 'lidé', 'lidí'])}` : name);

/** Kde na okraji obrazu stojí šipka ve směru `dx`, `dy` (px, dolů je plus) od jeho středu. */
export function edgeSpot(dx: number, dy: number, { left, top, right, bottom }: Box): Spot {
  const [halfWide, halfHigh] = [Math.max(right - left, 0) / 2, Math.max(bottom - top, 0) / 2];
  const reach = Math.min(dx ? halfWide / Math.abs(dx) : Infinity, dy ? halfHigh / Math.abs(dy) : Infinity);
  const far = Number.isFinite(reach) ? reach : 0;
  return { x: left + halfWide + dx * far, y: top + halfHigh + dy * far, angle: (Math.atan2(dy, dx) * 180) / Math.PI };
}

/** Šipka, která by padla pod kartu v levém dolním rohu, uhne: u levého kraje nad ni, u dolního vedle ní. */
export function besideCard(spot: Spot, card: { right: number; top: number }, { left }: Box): Spot {
  if (spot.x >= card.right + WIDE / 2 || spot.y <= card.top) return spot;
  return spot.x <= left + 1 ? { ...spot, y: card.top } : { ...spot, x: card.right + WIDE / 2 };
}

/** Šipky stejným směrem se posunou pod sebe, u dolního kraje nad sebe. */
export function spreadSpots(spots: Spot[], { top, bottom }: Box): Spot[] {
  const placed: Spot[] = [];
  for (const spot of spots) {
    const step = spot.y > (top + bottom) / 2 ? -HIGH : HIGH;
    let { y } = spot;
    while (placed.some((other) => Math.abs(other.x - spot.x) < WIDE && Math.abs(other.y - y) < HIGH)) y += step;
    placed.push({ ...spot, y });
  }
  return placed;
}

/** Část úsečky uvnitř obdélníku: čára za jeho okraj na okraji skončí. `null` = celá je venku. */
export function clipLine(from: [number, number], to: [number, number], { left, top, right, bottom }: Box): [[number, number], [number, number]] | null {
  const [dx, dy] = [to[0] - from[0], to[1] - from[1]];
  let [start, end] = [0, 1];
  for (const [step, room] of [[-dx, from[0] - left], [dx, right - from[0]], [-dy, from[1] - top], [dy, bottom - from[1]]] as const) {
    if (step === 0 && room < 0) return null;
    if (step < 0) start = Math.max(start, room / step);
    if (step > 0) end = Math.min(end, room / step);
  }
  if (start > end) return null;
  const at = (t: number): [number, number] => [from[0] + dx * t, from[1] + dy * t];
  return [at(start), at(end)];
}
