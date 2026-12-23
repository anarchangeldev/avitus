// Počítání nad dlaždicemi mapy, bez sítě a bez kreslení. Rovina v km jako v lib/relief.ts, mřížka s bodem v rohu buněk.
export type Point = [number, number];

/** Objednávka, na kterou už nikdo nečeká. */
export const DROPPED = 'zrušeno';

export interface Area {
  x: number; // jihozápadní roh, km
  y: number;
  size: number;
  cells: number;
}

const EARTH = 6378.137;
export const COS50 = Math.cos((50 * Math.PI) / 180);
const WORLD = 2 * Math.PI * EARTH * COS50; // šířka světa v rovině

export interface TileSpot { z: number; x: number; y: number; west: number; north: number; side: number }

/** Dlaždice, které čtverec překrývají; nejdřív ty u místa, na které se člověk dívá. */
export function tilesOf({ x, y, size }: Omit<Area, 'cells'>, z: number, focus: Point): TileSpot[] {
  const side = WORLD / 2 ** z;
  const found: TileSpot[] = [];
  for (let tx = Math.floor((x + WORLD / 2) / side); tx * side - WORLD / 2 < x + size; tx++) {
    for (let ty = Math.floor((WORLD / 2 - y - size) / side); WORLD / 2 - ty * side > y; ty++) {
      found.push({ z, x: tx, y: ty, west: tx * side - WORLD / 2, north: WORLD / 2 - ty * side, side });
    }
  }
  return found.sort((a, b) => farFrom(a, focus) - farFrom(b, focus));
}

/** Jak daleko (km) je bod od dlaždice; 0 = leží v ní. */
export function farFrom({ west, north, side }: TileSpot, [x, y]: Point): number {
  return Math.hypot(Math.max(west - x, 0, x - west - side), Math.max(north - side - y, 0, y - north));
}

/** Vyplní mnohoúhelník (i s dírami) hodnotou; body v souřadnicích mřížky, sloupec a řádek. */
export function fill(grid: Uint8Array, points: number, rings: Point[][], value: number): void {
  let [top, bottom] = [Infinity, -Infinity];
  for (const ring of rings) for (const [, row] of ring) [top, bottom] = [Math.min(top, row), Math.max(bottom, row)];
  for (let row = Math.max(Math.ceil(top), 0); row <= Math.min(Math.floor(bottom), points - 1); row++) {
    const cuts: number[] = [];
    for (const ring of rings) for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [[c1, r1], [c2, r2]] = [ring[i]!, ring[j]!];
      if (r1 > row !== r2 > row) cuts.push(c1 + ((row - r1) / (r2 - r1)) * (c2 - c1));
    }
    cuts.sort((a, b) => a - b);
    for (let i = 0; i + 1 < cuts.length; i += 2) {
      const [from, to] = [Math.max(Math.ceil(cuts[i]!), 0), Math.min(Math.floor(cuts[i + 1]!), points - 1)];
      if (to >= from) grid.fill(value, row * points + from, row * points + to + 1);
    }
  }
}

/** Hranice Česka hrubě a s rezervou: dál už ČÚZK nic nemá, tak se ho ani neptat. */
const CZECH: Point[] = [[12.0, 50.35], [12.9, 50.55], [13.6, 50.85], [14.2, 51.0], [14.3, 51.15], [15.1, 51.12], [15.4, 50.9], [16.3, 50.75],
  [16.75, 50.55], [16.9, 50.55], [17.9, 50.42], [18.95, 49.75], [18.95, 49.4], [18.1, 48.98], [17.2, 48.75], [16.95, 48.52], [15.9, 48.65],
  [15.0, 48.9], [14.7, 48.48], [13.75, 48.68], [12.55, 49.4], [12.3, 49.85]];

export function inCzechia([lon, lat]: Point): boolean {
  let within = false;
  for (let i = 0, j = CZECH.length - 1; i < CZECH.length; j = i++) {
    const [[x1, y1], [x2, y2]] = [CZECH[i]!, CZECH[j]!];
    if (y1 > lat !== y2 > lat && lon < x1 + ((lat - y1) / (y2 - y1)) * (x2 - x1)) within = !within;
  }
  return within;
}

/** Rozdělí domy na dávky, ať se mezi nimi stihne překreslit obraz (tvar dat popisuje worker.ts). */
export function batches(blocks: Float32Array, most = 45_000): Float32Array[] {
  const made: Float32Array[] = [];
  let [from, count] = [0, 0];
  for (let i = 0; i < blocks.length;) {
    count += blocks[i + 4]!;
    i += 5 + blocks[i + 4]! * 5;
    if (count < most && i < blocks.length) continue;
    made.push(blocks.subarray(from, i));
    [from, count] = [i, 0];
  }
  return made;
}

export function surface(ring: Point[]): number {
  return Math.abs(ring.reduce((sum, [x, y], i) => sum + x * ring[(i + 1) % ring.length]![1] - ring[(i + 1) % ring.length]![0] * y, 0)) / 2;
}

function hull(points: Point[]): Point[] {
  const sorted = [...points].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const half = (list: Point[]) => {
    const made: Point[] = [];
    for (const p of list) {
      while (made.length > 1) {
        const [a, b] = [made.at(-2)!, made.at(-1)!];
        if ((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) > 0) break;
        made.pop();
      }
      made.push(p);
    }
    return made.slice(0, -1);
  };
  return [...half(sorted), ...half(sorted.reverse())];
}

/** Nejmenší obdélník kolem půdorysu; úhel delší strany ve stupních. */
export function boxAround(ring: Point[]): { x: number; y: number; wide: number; deep: number; angle: number } | null {
  const edge = hull(ring);
  if (edge.length < 3) return null;
  let best: { x: number; y: number; wide: number; deep: number; angle: number } | null = null;
  for (let i = 0; i < edge.length; i++) {
    const [[x1, y1], [x2, y2]] = [edge[i]!, edge[(i + 1) % edge.length]!];
    const long = Math.hypot(x2 - x1, y2 - y1);
    if (!long) continue;
    const [c, s] = [(x2 - x1) / long, (y2 - y1) / long];
    let [low, high, near, far] = [Infinity, -Infinity, Infinity, -Infinity];
    for (const [x, y] of edge) {
      const [u, v] = [x * c + y * s, y * c - x * s];
      [low, high, near, far] = [Math.min(low, u), Math.max(high, u), Math.min(near, v), Math.max(far, v)];
    }
    const [wide, deep] = [high - low, far - near];
    if (best && wide * deep >= best.wide * best.deep) continue;
    const [u, v] = [(low + high) / 2, (near + far) / 2];
    const angle = (Math.atan2(s, c) * 180) / Math.PI + (wide < deep ? 90 : 0);
    best = { x: u * c - v * s, y: u * s + v * c, wide: Math.max(wide, deep), deep: Math.min(wide, deep), angle: ((angle % 180) + 180) % 180 };
  }
  return best;
}

/** Hodnota mezi body obrázku; `u`, `v` v obrazových bodech. */
export function between(values: Float32Array, wide: number, high: number, u: number, v: number): number {
  const [c, r] = [Math.min(Math.max(u, 0), wide - 1.001), Math.min(Math.max(v, 0), high - 1.001)];
  const [col, row] = [Math.floor(c), Math.floor(r)];
  const [p, q, at] = [c - col, r - row, row * wide + col];
  return (values[at]! * (1 - p) + values[at + 1]! * p) * (1 - q) + (values[at + wide]! * (1 - p) + values[at + wide + 1]! * p) * q;
}

/** Louka, na které stojí domy hustě, je zástavba. */
export function builtUp(cover: Uint8Array, houses: Uint8Array, points: number): void {
  const reach = 3;
  const sums = new Uint32Array((points + 1) ** 2);
  for (let row = 0; row < points; row++) for (let col = 0, line = 0; col < points; col++) {
    line += houses[row * points + col]!;
    sums[(row + 1) * (points + 1) + col + 1] = sums[row * (points + 1) + col + 1]! + line;
  }
  for (let row = 0; row < points; row++) for (let col = 0; col < points; col++) {
    if (cover[row * points + col] !== 0) continue;
    const [r1, r2] = [Math.max(row - reach, 0), Math.min(row + reach + 1, points)];
    const [c1, c2] = [Math.max(col - reach, 0), Math.min(col + reach + 1, points)];
    const at = (r: number, c: number) => sums[r * (points + 1) + c]!;
    if (at(r2, c2) - at(r1, c2) - at(r2, c1) + at(r1, c1) > (r2 - r1) * (c2 - c1) * 0.18) cover[row * points + col] = 3;
  }
}
