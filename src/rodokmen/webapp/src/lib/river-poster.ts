// Řeka jako plakát: jedno velké SVG, které zůstane ostré v každé velikosti papíru. Světlé i v tmavém vzhledu,
// jména u všech, bez ovládání. Rozmístění je z river.ts, tady se jen kreslí.
import type { Tree, TreePerson } from '../generated/site-data';
import { escapeHtml } from './format.ts';

const CELL = 72; // jako řeka na obrazovce
const YEAR = 7.5;
const RADIUS = 17;
const SIDE = 70; // letopočty vlevo
const HEAD = 150; // nadpis
const FOOT = 90; // popisky pod posledními lidmi a patička
const PAPER = { wide: 1.47, tall: 1 / 1.4 }; // papír A bez okrajů; o kousek nižší, ať se nic nepřelije na druhou stranu
const STRETCH = [0.7, 3] as const; // kolikrát se roky smí stáhnout, ať je písmo větší, a roztáhnout, když papír zbývá
const LETTER = 0.56; // průměrná šířka písmene k jeho výšce
const INK = '#2f2720', MUTED = '#75695c', QUIET = '#b9ac98';

export interface PosterPerson extends Pick<TreePerson, 'id' | 'sex' | 'years' | 'living'> {
  short: [string, string];
  x: number; // sloupec
  year: number;
  color: string;
  line: string | null; // jméno rodu, když ho známe
  flow: number; // kolik předků do člověka vtéká; 0 = mimo hlavní proud
  photo: string | null;
}
export interface Poster { svg: string; wide: boolean }

/** Jen vybraní lidé a co je mezi nimi. */
export function treeOf(tree: Tree, ids: ReadonlySet<string>, root: string): Tree {
  return {
    root, persons: tree.persons.filter(({ id }) => ids.has(id)),
    parents: tree.parents.filter(({ parent, child }) => ids.has(parent) && ids.has(child)),
    couples: tree.couples.filter(({ partners }) => partners.every((id) => ids.has(id))),
  };
}

export function posterSvg(people: PosterPerson[], tree: Tree, title: string, note: string): Poster {
  const e = escapeHtml;
  const [columns, years] = [people.map(({ x }) => x), people.map(({ year }) => year)];
  const [west, first, last] = [Math.min(...columns), Math.min(...years), Math.max(...years)];
  const wide = (Math.max(...columns) - west + 1.6) * CELL + SIDE;
  const tall = (last - first) * YEAR;
  const landscape = wide >= tall + HEAD + FOOT;
  const ratio = landscape ? PAPER.wide : PAPER.tall;
  const stretch = Math.min(Math.max((wide / ratio - HEAD - FOOT) / Math.max(tall, 1), STRETCH[0]), STRETCH[1]);
  const height = Math.max(tall * stretch + HEAD + FOOT, wide / ratio);
  const width = Math.max(wide, height * ratio);
  const left = SIDE + (width - wide) / 2 + CELL * 0.8;
  const at = new Map(people.map((one) => [one.id, { ...one, px: r(left + (one.x - west) * CELL), py: r(HEAD + (one.year - first) * YEAR * stretch) }]));
  type Placed = PosterPerson & { px: number; py: number };

  // --- proudy: rodiče se slijí a tečou k dětem; hlavní proud je navrch
  const streams: { main: boolean; path: string }[] = [];
  const ribbon = (ax: number, ay: number, bx: number, by: number, color: string, thick: number, main: boolean, unsure = false) => {
    const bend = r((by - ay) * 0.5);
    streams.push({ main, path: `<path d="M${ax} ${ay}C${ax} ${r(ay + bend)} ${bx} ${r(by - bend)} ${bx} ${by}" stroke="${e(color)}" stroke-width="${r(thick)}" opacity="${main ? 0.85 : 0.5}"${unsure ? ' stroke-dasharray="5 6"' : ''}/>` });
  };
  const thick = ({ flow }: Placed) => (flow ? 6 + 2.6 * Math.sqrt(flow) : 4);
  const families = new Map<string, { parents: Placed[]; children: Placed[] }>();
  const family = (ids: string[]) => {
    const key = [...ids].sort().join();
    if (!families.has(key)) families.set(key, { parents: key.split(',').map((id) => at.get(id)!), children: [] });
    return families.get(key)!;
  };
  for (const child of at.values()) {
    const up = tree.parents.filter((link) => link.preferred && link.child === child.id).map(({ parent }) => parent);
    if (up.length) family(up).children.push(child);
  }
  for (const { partners } of tree.couples) if (partners.length === 2) family([...partners]);
  for (const { parents, children } of families.values()) {
    const [one, other] = parents as [Placed, Placed?];
    const [jx, jy] = other ? [r((one.px + other.px) / 2), r(Math.max(one.py, other.py) + YEAR * 4 * stretch)] : [one.px, one.py];
    if (other) for (const parent of parents) ribbon(parent.px, parent.py, jx, jy, parent.color, thick(parent), parent.flow > 0 && (!children.length || children.some(({ flow }) => flow > 0)));
    for (const child of children) {
      const from = parents.find(({ color }) => color === child.color) ?? one;
      ribbon(jx, jy, child.px, child.py, from.color, thick(child), child.flow > 0 && parents.some(({ flow }) => flow > 0));
    }
  }
  for (const { parent, child, preferred } of tree.parents) if (!preferred) {
    const [from, to] = [at.get(parent)!, at.get(child)!];
    ribbon(from.px, from.py, to.px, to.py, QUIET, 1.5, false, true);
  }

  // --- letopočty
  const step = [10, 25, 50].find((span) => span * YEAR * stretch > 60) ?? 100;
  const rows: string[] = [];
  for (let year = Math.ceil(first / step) * step; year <= last; year += step) {
    const y = r(HEAD + (year - first) * YEAR * stretch);
    rows.push(`<line x1="${SIDE - 8}" y1="${y}" x2="${r(width)}" y2="${y}" stroke="#e9e2d5"/><text x="8" y="${y + 6}" font-size="18" fill="${MUTED}">${year}</text>`);
  }

  // --- lidé
  const shape = ({ sex, px, py }: Placed, size: number, rest: string) => (sex === 'M'
    ? `<rect x="${r(px - size * 0.9)}" y="${r(py - size * 0.9)}" width="${r(size * 1.8)}" height="${r(size * 1.8)}" rx="${r(size * 0.38)}" ${rest}/>`
    : `<circle cx="${px}" cy="${py}" r="${size}" ${rest}/>`);
  const clips: string[] = [];
  const persons = [...at.values()].map((one) => {
    const mark = one.living && !one.short[1] ? '' : one.short.filter(Boolean).map((part) => /\p{L}/u.exec(part)?.[0] ?? '?').join('');
    let inside = `<text x="${one.px}" y="${r(one.py + 5)}" font-size="14" font-weight="600">${e(mark)}</text>`;
    if (one.photo) {
      const clip = `tvar-${clips.length}`;
      clips.push(`<clipPath id="${clip}">${shape(one, RADIUS - 1.5, '')}</clipPath>`);
      inside = `<image href="${e(one.photo)}" x="${r(one.px - RADIUS)}" y="${r(one.py - RADIUS)}" width="${RADIUS * 2}" height="${RADIUS * 2}" preserveAspectRatio="xMidYMin slice" clip-path="url(#${clip})"/>`;
    }
    const lines = one.short.filter(Boolean).map((text) => {
      const size = r(Math.min(12.5, (CELL - 4) / (text.length * LETTER)));
      return `<tspan x="${one.px}" dy="13.5" font-size="${size}">${e(text)}</tspan>`;
    });
    if (one.years) lines.push(`<tspan x="${one.px}" dy="13" font-size="${r(Math.min(11, (CELL - 4) / (one.years.length * LETTER)))}" fill="${MUTED}">${e(one.years)}</tspan>`);
    return `${shape(one, RADIUS, `fill="${one.living ? '#fff' : e(one.color)}" stroke="${one.living ? e(one.color) : '#fff'}" stroke-width="${one.living ? 3 : 1.5}"`)}${inside}
      <text y="${r(one.py + RADIUS + 1)}" paint-order="stroke" stroke="#fff" stroke-width="3" stroke-linejoin="round">${lines.join('')}</text>`;
  });

  // --- jména rodů nad nejstarším z nich
  const heads = new Map<string, Placed[]>();
  for (const one of at.values()) if (one.line) heads.set(one.line, [...(heads.get(one.line) ?? []), one]);
  const names = [...heads].filter(([, members]) => members.length > 2).map(([name, members]) => {
    const top = members.reduce((a, b) => (b.py < a.py ? b : a));
    return `<text x="${top.px}" y="${r(top.py - RADIUS - 9)}" paint-order="stroke" stroke="#fff" stroke-width="4" stroke-linejoin="round" font-family="Georgia, serif" font-style="italic" font-weight="600" font-size="22" fill="${e(top.color)}">${e(name)}</text>`;
  });

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${r(width)} ${r(height)}" role="img" aria-label="${e(title)}" font-family="system-ui, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif" fill="${INK}">
    <defs>${clips.join('')}</defs>
    <rect width="100%" height="100%" fill="#fff"/>
    <g>${rows.join('')}</g>
    <text x="8" y="62" font-family="Georgia, serif" font-size="58">${e(title)}</text><text x="10" y="94" font-size="20" fill="${MUTED}">${e(note)}</text>
    <g fill="none" stroke-linecap="round">${streams.sort((a, b) => Number(a.main) - Number(b.main)).map(({ path }) => path).join('')}</g>
    <g text-anchor="middle">${persons.join('')}${names.join('')}</g></svg>`;
  return { svg, wide: landscape };
}

const r = (value: number) => Math.round(value * 10) / 10;
