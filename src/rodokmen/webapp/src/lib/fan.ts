// Vějíř předků (360°) jako SVG: port kreslení `fan_chart.py --web` z dosavadního webu. Kreslí ho sestavení
// i prohlížeč (každý divák má svůj).
import type { Slot } from '../generated/site-data';
import { escapeHtml, href } from './format.ts';

export interface FanLine {
  id: string;
  color: string;
  label?: string;
}

export interface FanOptions {
  link: boolean;
  /** Oříznutí na kreslené generace, pro náhled na stránce. */
  compact: boolean;
  /** Kolik generací za středem má náhled ukázat; jinak čtyři. */
  generations?: number;
}

const SIZE = 4520;
const CENTER = SIZE / 2;
const RINGS: [number, number][] = [[0, 240], [240, 440], [440, 650], [650, 880], [880, 1100], [1100, 1380],
  [1380, 1640], [1640, 1870], [1870, 2010], [2010, 2130], [2130, 2240]];
/** Další generace mají tenké prstence za okrajem; čtou se po přiblížení. */
const OUTER_WIDTH = 100;
const ring = (g: number): [number, number] => {
  const start = RINGS[RINGS.length - 1]![1] + (g - RINGS.length) * OUTER_WIDTH;
  return RINGS[g] ?? [start, start + OUTER_WIDTH];
};
const COMPACT_GENERATIONS = 4;
/** Barvy větví praprarodičů, kde rod vlastní barvu nemá. */
const BASE = ['#EFB45F', '#F09A78', '#E58AA6', '#B99AE0', '#86B8E8', '#6FCBB9', '#9CD17A', '#D3D46A'];
const LIGHT = [0, 0, 0, 0, 0.18, 0.32, 0.44, 0.55, 0.64, 0.72, 0.78];
const SIDE = ['#E9DFCF', '#D6E2EC']; // otcova a matčina polovina, generace 1–2
const EMPTY = '#ECE8E0';
const FONT = 'Helvetica Neue, Helvetica, Arial, sans-serif';
const MIN_FONT = [0, 0, 0, 0, 0, 15, 13, 11, 9.5, 8.5, 7.5];
const MAX_FONT = [0, 0, 0, 0, 0, 26, 22, 18, 14, 11, 9];
const ARC_NAME = [0, 40, 34, 30, 27];
const ARC_YEARS = [0, 30, 27, 24, 22];
const FADED = new Set(['probable', 'foreign_tree', 'disputed']);

const generation = (number: number) => Math.floor(Math.log2(number));

function mix(color: string, t: number): string {
  const channel = (i: number) => {
    const value = parseInt(color.slice(i, i + 2), 16);
    return Math.round(value + (255 - value) * t).toString(16).padStart(2, '0').toUpperCase();
  };
  return `#${channel(1)}${channel(3)}${channel(5)}`;
}

function point(radius: number, angle: number): string {
  const t = (angle * Math.PI) / 180;
  return `${(CENTER + radius * Math.sin(t)).toFixed(1)},${(CENTER - radius * Math.cos(t)).toFixed(1)}`;
}

function sector(r0: number, r1: number, a0: number, a1: number): string {
  const large = a1 - a0 > 180 ? 1 : 0;
  return `M${point(r1, a0)} A${r1},${r1} 0 ${large} 1 ${point(r1, a1)} `
    + `L${point(r0, a1)} A${r0},${r0} 0 ${large} 0 ${point(r0, a0)} Z`;
}

function angles(number: number): [number, number] {
  const count = 2 ** generation(number);
  const span = 360 / count;
  return [180 + (number - count) * span, 180 + (number - count + 1) * span];
}

interface Chart {
  slots: Map<number, Slot>;
  lines: Map<string, FanLine>;
  prefix: string;
}

/** Sporné spojení u osoby nebo u někoho mezi ní a středem: nejistá je celá větev nad ním. */
function uncertain(chart: Chart, number: number): boolean {
  for (let k = number; k >= 1; k = Math.floor(k / 2)) {
    if (chart.slots.get(k)?.certainty === 'disputed') return true;
  }
  return false;
}

function fill(chart: Chart, number: number): string {
  const g = generation(number);
  const slot = chart.slots.get(number);
  if (!slot) return EMPTY;
  if (g === 0) return '#5B4A3A';
  if (g <= 2) return SIDE[(number >> (g - 1)) & 1]!;
  const line = slot.line === null ? undefined : chart.lines.get(slot.line);
  const color = mix(line?.color ?? BASE[(number >> (g - 3)) - 8]!, LIGHT[g] ?? LIGHT.at(-1)!);
  if (uncertain(chart, number)) return mix(color, 0.6);
  return FADED.has(slot.certainty) ? mix(color, 0.45) : color;
}

function shape(number: number): string {
  const g = generation(number);
  if (g === 0) return `<circle cx="${CENTER}" cy="${CENTER}" r="${ring(0)[1]}"/>`;
  return `<path d="${sector(...ring(g), ...angles(number))}"/>`;
}

function background(chart: Chart, number: number): string {
  const g = generation(number);
  const [r0, r1] = ring(g);
  if (g === 0) {
    return `<circle cx="${CENTER}" cy="${CENTER}" r="${r1}" fill="${fill(chart, number)}" stroke="#fff" stroke-width="3"/>`;
  }
  const [a0, a1] = angles(number);
  const area = `<path${chart.slots.has(number) ? '' : ' class="empty"'} d="${sector(r0, r1, a0, a1)}" fill="${fill(chart, number)}" stroke="#FBF8F2" `
    + `stroke-width="${g < 6 ? 3 : 1.6}"/>`;
  if (!chart.slots.has(number) || !uncertain(chart, number)) return area;
  const inset = g < 6 ? 4 : 2;
  return `${area}<path d="${sector(r0 + inset, r1 - inset, a0 + 0.4, a1 - 0.4)}" fill="none" stroke="#A0703A" `
    + `stroke-width="${g < 6 ? 2.4 : 1.4}" stroke-dasharray="${g < 6 ? '10 7' : '5 4'}"/>`;
}

interface Label {
  text: string;
  size: number;
  attributes: string;
  person?: string | null;
}

/** Čí jméno to je: kontrola vydání si to ověří (`data-os`). */
const named = (id: string | null | undefined) => (id ? ` data-os="${escapeHtml(id)}"` : '');

/** Vnitřní prstence: text po oblouku; dole se čte zevnitř ven, aby nestál na hlavě. */
function arcLabels(chart: Chart, number: number, labels: Label[]): { defs: string[]; texts: string[] } {
  const g = generation(number);
  const [r0, r1] = ring(g);
  const [a0, a1] = angles(number);
  const middle = (a0 + a1) / 2 % 360;
  const bottom = middle > 90 && middle < 270;
  const total = labels.reduce((sum, label) => sum + label.size * 1.25, 0);
  let edge = (r0 + r1) / 2 + total / 2;
  let radii = labels.map((label) => {
    edge -= label.size * 1.25;
    return edge + label.size * 1.25 * 0.28;
  });
  if (bottom) radii = radii.reverse().map((radius, i) => radius + labels[i]!.size * 0.55);
  const pad = Math.min(3, (a1 - a0) * 0.04);
  const [b0, b1] = [a0 + pad, a1 - pad];
  const large = b1 - b0 > 180 ? 1 : 0;
  const defs: string[] = [];
  const texts: string[] = [];
  labels.forEach(({ text, size, attributes, person }, i) => {
    const radius = radii[i]!;
    const id = `${chart.prefix}${number}_${i}`;
    const length = (((b1 - b0) * Math.PI) / 180) * radius;
    const fitted = Math.min(size, length / (0.56 * Math.max(text.length, 1)));
    const [from, to, sweep] = bottom ? [b1, b0, 0] : [b0, b1, 1];
    defs.push(`<path id="${id}" d="M${point(radius, from)} A${radius.toFixed(1)},${radius.toFixed(1)} `
      + `0 ${large} ${sweep} ${point(radius, to)}" fill="none"/>`);
    texts.push(`<text font-size="${fitted.toFixed(1)}" ${attributes}${named(person)}><textPath href="#${id}" startOffset="50%" `
      + `text-anchor="middle">${escapeHtml(text)}</textPath></text>`);
  });
  return { defs, texts };
}

const fit = (text: string, space: number, max: number, min: number) =>
  Math.max(min, Math.min(max, space / (0.56 * Math.max(text.length, 1))));

/** Vnější prstence: text po paprsku, roky pod jménem jen když se vejdou. */
function rayLabel(number: number, { id, name, years }: Slot['person'], style: string): string {
  const g = generation(number);
  const [r0, r1] = ring(g);
  const [a0, a1] = angles(number);
  const middle = (a0 + a1) / 2;
  const radius = (r0 + r1) / 2;
  const depth = r1 - r0 - 22;
  const arc = (((a1 - a0) * Math.PI) / 180) * radius;
  const [max, min] = [MAX_FONT[g] ?? MAX_FONT.at(-1)!, MIN_FONT[g] ?? MIN_FONT.at(-1)!];
  let first = fit(name, depth, max, min);
  const second = years ? fit(years, depth, max * 0.85, min * 0.9) : 0;
  const two = years !== '' && arc >= (first + second) * 1.15;
  if (!two) first = Math.min(first, arc / 1.25);
  const rotation = middle % 360 < 180 ? middle - 90 : middle + 90;
  const at = `transform="translate(${point(radius, middle)}) rotate(${rotation.toFixed(2)})"`;
  const line = (y: number, size: number, text: string, weight: string) =>
    `<text y="${y.toFixed(1)}" text-anchor="middle" font-size="${size.toFixed(1)}"${weight} ${style}>`
    + `${escapeHtml(text)}</text>`;
  if (!two) return `<g ${at}>${line(first * 0.35, first, name, ` font-weight="600"${named(id)}`)}</g>`;
  const height = (first + second) * 1.08;
  return `<g ${at}>${line(-height / 2 + first * 0.85, first, name, ` font-weight="600"${named(id)}`)}`
    + `${line(height / 2 - second * 0.15, second, years, '')}</g>`;
}

function labelsOf(chart: Chart, slot: Slot): { defs: string[]; texts: string[] } {
  const g = generation(slot.number);
  const { id, name, years } = slot.person;
  const italic = FADED.has(slot.certainty) || uncertain(chart, slot.number);
  const style = italic ? 'font-style="italic" fill="#2B2620"' : 'fill="#1F1A15"';
  if (g === 0) {
    const line = (dy: number, attributes: string, text: string) =>
      `<text x="${CENTER}" y="${CENTER + dy}" text-anchor="middle" ${attributes}>${escapeHtml(text)}</text>`;
    return { defs: [], texts: [
      line(-8, `font-size="44" font-weight="700" fill="#FFF8EE"${named(id)}`, name),
      line(46, 'font-size="34" fill="#F1E3CF"', years),
    ] };
  }
  if (g > 4) return { defs: [], texts: [rayLabel(slot.number, slot.person, style)] };
  const labels: Label[] = [];
  const line = slot.line === null ? undefined : chart.lines.get(slot.line);
  // u jiného než hlavního člověka může celá třetí generace patřit k jednomu rodu: stačí ho napsat jednou
  const first = [8, 9, 10, 11, 12, 13, 14, 15].find((number) => chart.slots.get(number)?.line === slot.line);
  if (g === 3 && line?.label && first === slot.number) {
    labels.push({
      text: line.label.toLocaleUpperCase('cs'), size: 21,
      attributes: 'font-weight="700" letter-spacing="4" fill="#5A4632"',
    });
  }
  labels.push({ text: name, size: ARC_NAME[g]!, attributes: `font-weight="600" ${style}`, person: id });
  if (years) labels.push({ text: years, size: ARC_YEARS[g]!, attributes: style });
  return arcLabels(chart, slot.number, labels);
}

export function fanSvg(slots: Slot[], lines: FanLine[], opts: FanOptions): string {
  const last = opts.compact ? opts.generations ?? COMPACT_GENERATIONS
    : Math.max(RINGS.length - 1, ...slots.map((slot) => generation(slot.number)));
  const chart: Chart = {
    slots: new Map(slots.filter((slot) => generation(slot.number) <= last).map((slot) => [slot.number, slot])),
    lines: new Map(lines.map((line) => [line.id, line])),
    prefix: opts.compact ? 'c' : 'p',
  };
  // Vedle známých se kreslí i prázdná pole jejich rodičů.
  const numbers = new Set([1, ...chart.slots.keys()]);
  for (const number of chart.slots.keys()) {
    for (const parent of [2 * number, 2 * number + 1]) if (generation(parent) <= last) numbers.add(parent);
  }
  const paths: string[] = [];
  const defs: string[] = [];
  const texts: string[] = [];
  const links: string[] = [];
  for (const number of [...numbers].sort((a, b) => a - b)) {
    paths.push(background(chart, number));
    const slot = chart.slots.get(number);
    if (!slot) continue;
    const { id, name, years } = slot.person;
    if (opts.link && id) {
      links.push(`<a href="${escapeHtml(href.person(id))}"><title${named(id)}>${escapeHtml(`${name} ${years}`.trim())}</title>`
        + `${shape(number)}</a>`);
    }
    const label = labelsOf(chart, slot);
    defs.push(...label.defs);
    texts.push(...label.texts);
  }
  // Náhled se ořízne na nejvzdálenější kreslenou generaci, ať kolem pár předků nezůstane prázdno.
  const outer = opts.compact ? generation(Math.max(...numbers)) : last;
  const edge = opts.compact ? ring(outer)[1] + 10 : Math.max(CENTER, ring(outer)[1] + 20);
  const box = `${CENTER - edge} ${CENTER - edge} ${2 * edge} ${2 * edge}`;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${box}" font-family="${FONT}" class="fan">`
    + `<defs>${defs.join('')}</defs>${paths.join('')}${texts.join('')}<g class="fan-links">${links.join('')}</g></svg>`;
}
