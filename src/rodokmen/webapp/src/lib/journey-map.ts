// Malá mapa v Cestě časem: obrys hranic a velkých řek, body narození a úmrtí. Souřadnice jsou v kilometrech od
// severozápadního rohu základní krajiny (src/relief/base.json); obrys je ve stránce jednou, scény na něj jen odkazují.
import type { FactRow } from '../generated/site-data';
import { escapeHtml } from './format.ts';
import { lifeUrl } from './lives.ts';
import { plane, type ReliefFile } from './relief.ts';

export type Point = [x: number, y: number];
export interface Place { name: string; at: Point }
/** Jen u mrtvých a jen střed obce. */
export interface Places { born: Place | null; died: Place | null }
export type Frame = [x: number, y: number, width: number, height: number];
export type ToMap = (lat: number, lon: number) => Point;

/** Co mapa ukáže vždycky: celé Česko a pro představu Praha. */
export interface MapBase { frame: Frame; prague: Point }

export const NOWHERE: Places = { born: null, died: null };
const CZECHIA: [lat: number, lon: number][] = [[51.06, 12.09], [48.55, 18.86]];
const EDGE = 15; // km kolem
const RIVER = 60; // kratší řeky jsou na malé mapě jen šum: tolik čísel musí čára mít
const SAME = 2; // km: blíž je to totéž místo
const ROOM = 60; // km: tak daleko od bodu se ještě vejde popisek

const round = (value: number) => Math.round(value * 10) / 10;

export const mapper = ({ x, y, size }: Pick<ReliefFile, 'x' | 'y' | 'size'>): ToMap => (lat, lon) => {
  const [east, north] = plane(lon, lat);
  return [round(east - x), round(y + size - north)];
};

export function placesOf(facts: FactRow[], toMap: ToMap): Places {
  const of = (...kinds: FactRow['kind'][]): Place | null => {
    const spot = kinds.flatMap((kind) => facts.filter((fact) => fact.kind === kind)).find((fact) => fact.spot)?.spot;
    return spot ? { name: spot.name, at: toMap(spot.lat, spot.lon) } : null;
  };
  return { born: of('birth', 'baptism'), died: of('death', 'burial') };
}

export const mapBase = (toMap: ToMap): MapBase => ({ frame: around(CZECHIA.map(([lat, lon]) => toMap(lat, lon))), prague: toMap(50.087, 14.421) });

/** Výřez rozšířený tak, aby v něm byla i tahle místa. Skoro vždy stačí Česko, takže se scény dají srovnat. */
export function widened([left, top, width, height]: Frame, places: Place[]): Frame {
  const outside = places.map(({ at }) => at).filter(([x, y]) => x < left || x > left + width || y < top || y > top + height);
  return outside.length ? around([[left + EDGE, top + EDGE], [left + width - EDGE, top + height - EDGE], ...outside]) : [left, top, width, height];
}

function around(points: Point[]): Frame {
  const [xs, ys] = [points.map(([x]) => x), points.map(([, y]) => y)];
  const [left, top] = [Math.floor(Math.min(...xs)) - EDGE, Math.floor(Math.min(...ys)) - EDGE];
  return [left, top, Math.ceil(Math.max(...xs)) + EDGE - left, Math.ceil(Math.max(...ys)) + EDGE - top];
}

/** Čáry, které do výřezu zasahují, zaokrouhlené na kilometr. */
export function outline(base: Pick<ReliefFile, 'size' | 'cells' | 'borders' | 'rivers'>, [left, top, width, height]: Frame): { borders: string; rivers: string } {
  const km = base.size / base.cells / 100;
  const draw = (lines: number[][] = []) => lines.flatMap((line) => {
    const points: Point[] = [];
    for (let i = 0; i + 1 < line.length; i += 2) {
      const [x, y] = [Math.round(line[i]! * km), Math.round(line[i + 1]! * km)];
      const last = points.at(-1);
      if (!last || last[0] !== x || last[1] !== y) points.push([x, y]);
    }
    const inside = points.some(([x, y]) => x > left && x < left + width && y > top && y < top + height);
    return inside && points.length > 1 ? [`M${points.map((point) => point.join(' ')).join('L')}`] : [];
  }).join('');
  return { borders: draw(base.borders), rivers: draw(base.rivers?.filter((line) => line.length > RIVER)) };
}

const distance = (a: Place, b: Place) => Math.hypot(a.at[0] - b.at[0], a.at[1] - b.at[1]);

/** Odkud sem cesta přišla: rodiště nejbližší generace, u které ho známe. */
function wayText(here: Place, from: Place | null): string {
  if (!from) return '';
  const far = distance(here, from);
  if (far < SAME) return from.name === here.name ? 'Narození na stejném místě jako o generaci blíž.' : `Hned vedle: ${from.name}.`;
  return `Od místa ${from.name} je to vzdušnou čarou asi ${far < 20 ? Math.round(far) : Math.round(far / 5) * 5} km.`;
}

/** `before` jsou rodiště předchozích generací od nejmladší. Bez jediného bodu mapa není. */
export function journeyMapHtml(person: string, female: boolean, places: Places, before: Place[], { frame, prague }: MapBase): string {
  const { born, died } = places;
  const main = born ?? died;
  if (!main) return '';
  const e = escapeHtml;
  const text = born ? wayText(born, before.at(-1) ?? null) : '';
  const moved = born && died && distance(born, died) >= SAME;
  // Pětkrát za sebou stejná mapa nic neřekne, stačí věta.
  if (born && !moved && before.length && distance(born, before.at(-1)!) < SAME) return `<p class="j-stay">${e(text)}</p>`;
  const shown = widened(frame, [main, ...before, ...(moved ? [died] : [])]);
  const [left, , width] = shown;
  const size = width / 100; // body a písmo podle šířky výřezu
  const trail = [...before, ...(born ? [born] : [])];
  const dot = ({ at: [x, y] }: Place, kind: string, r: number) => `<circle class="${kind}" cx="${x}" cy="${y}" r="${round(r * size)}"/>`;
  const label = ({ name, at: [x, y] }: Place) => {
    const right = x > left + width * 0.6;
    return `<text x="${round(x + (right ? -3 : 3) * size)}" y="${round(y - 2 * size)}" font-size="${round(5 * size)}"${right ? ' text-anchor="end"' : ''}>${e(name)}</text>`;
  };
  const apart = Math.hypot(main.at[0] - prague[0], main.at[1] - prague[1]) > ROOM;
  const told = [born && `${female ? 'narozená' : 'narozený'} ${born.name}`, died && `${female ? 'zemřelá' : 'zemřelý'} ${died.name}`].filter(Boolean).join(', ');
  return `<figure class="j-map"><a href="${e(lifeUrl(person))}" aria-label="Ukázat na mapě: ${e(told)}">
    <svg viewBox="${shown.join(' ')}" aria-hidden="true"><use href="#j-land"/>
      ${apart ? `${dot({ name: '', at: prague }, 'city', 0.8)}<text class="city" x="${prague[0]}" y="${round(prague[1] + 5 * size)}" font-size="${round(3.8 * size)}" text-anchor="middle">Praha</text>` : ''}
      ${trail.length > 1 ? `<polyline class="way" points="${trail.map(({ at }) => at.join(',')).join(' ')}"/>` : ''}
      ${before.map((place) => dot(place, 'old', 1)).join('')}
      ${moved ? `<line class="life" x1="${born.at[0]}" y1="${born.at[1]}" x2="${died.at[0]}" y2="${died.at[1]}"/>${dot(died, 'end', 1.7)}` : ''}
      ${dot(main, born ? 'here' : 'end', 2.2)}${label(main)}
    </svg></a>
    ${text ? `<figcaption>${e(text)}</figcaption>` : ''}</figure>`;
}
