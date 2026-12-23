// Pomocník na pozadí: z veřejných map složí čtverec krajiny kdekoliv. Náš server o tom neví a nic nepočítá.
// Ven jdou jen čísla dlaždic a rohy čtverců, nic o rodině.
import earcut from 'earcut';
import { classifyRings, VectorTile } from '@mapbox/vector-tile';
import * as Lerc from 'lerc';
import wasm from 'lerc/lerc-wasm.wasm?url';
import { PbfReader } from 'pbf';

import { GRID, type Relief, type ReliefShape, seeded } from '../../relief.ts';
import { picture } from '../picture.ts';
import { type Area, between, boxAround, builtUp, COS50, DROPPED, fill, inCzechia, type Point, surface, type TileSpot, tilesOf } from './shapes.ts';
import { piece } from './store.ts';

export interface Order { id: number; level: 'mid' | 'near'; i: number; j: number; focus: Point; trees: number }

export interface Towns { x: number; y: number; size: number; points: number; cover: Uint8Array }

export type Part = {
  id: number; image: ImageBitmap;
  land: { file: ReliefShape; heights: Float32Array; cover: Uint8Array };
  houses: number[][]; blocks: Float32Array; trees: Float32Array; // stromy: x, y, výška
} | { id: number; error: string };

const MAP = 'https://tiles.openfreemap.org/planet';
const HEIGHTS = 'https://tiles.mapterhorn.com';
const CUZK = 'https://ags.cuzk.gov.cz/arcgis2/rest/services';
const TOWN = new Set(['residential', 'industrial', 'commercial', 'retail', 'railway', 'quarter', 'neighbourhood', 'suburb', 'garages', 'school', 'hospital', 'college', 'university']);
const COVER: Record<string, number> = { wood: 1, farmland: 2, grass: 0, wetland: 0, rock: 5, sand: 5, ice: 5 };
const MAIN = new Set(['motorway', 'trunk', 'primary']);
const ROADS = new Set([...MAIN, 'secondary', 'tertiary', 'minor']);

let address: Promise<string> | null = null;
let lerc: Promise<void> | null = null;

const send = (part: Part, moved: Transferable[] = []) => (self as unknown as Worker).postMessage(part, moved);

let towns: Towns | null = null;
const making = new Map<number, AbortController>();

self.onmessage = ({ data }: MessageEvent<Order | { drop: number } | { towns: Towns }>) => {
  if ('towns' in data) {
    towns = data.towns;
    return;
  }
  if ('drop' in data) return making.get(data.drop)?.abort();
  const stop = new AbortController();
  making.set(data.id, stop);
  make(data, stop.signal)
    .catch((error) => send({ id: data.id, error: stop.signal.aborted ? DROPPED : String(error) }))
    .finally(() => making.delete(data.id));
};

async function make({ id, level, i, j, focus, trees }: Order, stop: AbortSignal): Promise<void> {
  const { size, cells } = GRID[level];
  const area: Area = { x: i * size, y: j * size, size, cells };
  const [heights, surface, ...tiles] = await Promise.all([
    ground(area, stop), level === 'near' ? canopy(area) : null,
    ...tilesOf(area, level === 'near' ? 14 : 10, focus).map(async (spot) => ({ spot, body: await mapTile(spot) })),
  ]);
  await new Promise((done) => setTimeout(done)); // ať se mezitím dočte, co se už nemá skládat
  stop.throwIfAborted();
  const read = new Drawn(area, level);
  for (const { spot, body } of tiles) read.add(spot, body);
  const [file, cover] = [read.file(), read.cover()];
  const image = await painted({ file, points: cells + 1, heights, cover }, level);
  const grove = level === 'near' ? read.trees(heights, surface ?? new Float32Array(heights.length).fill(NaN), trees) : new Float32Array(0);
  send({ id, image, land: { file, heights, cover }, houses: read.houses, blocks: new Float32Array(read.blocks), trees: grove }, [image]);
}

const painted = (relief: Relief, level: 'mid' | 'near') => createImageBitmap(picture(relief, level) as OffscreenCanvas);

async function mapTile({ z, x, y }: TileSpot): Promise<ArrayBuffer> {
  address ??= fetch(MAP, { referrerPolicy: 'no-referrer' }).then(async (answer) => {
    if (!answer.ok) throw new Error(`mapa: ${answer.status}`);
    return ((await answer.json()) as { tiles: string[] }).tiles[0]!;
  });
  address.catch(() => { address = null; });
  const at = `${z}/${x}/${y}`;
  return piece(`${MAP}/${at}`, (await address).replace('{z}/{x}/{y}', at));
}

interface Point2 { x: number; y: number }

// ------------------------------------------------------------ co je na mapě

class Drawn {
  private readonly points: number;
  private readonly kinds: Uint8Array;
  private readonly built: Uint8Array;
  private readonly lines = { rivers: [] as number[][], streams: [] as number[][], roads: [] as number[][], tracks: [] as number[][], rails: [] as number[][], waters: [] as number[][] };
  readonly houses: number[][] = [];
  readonly blocks: number[] = [];

  constructor(private readonly area: Area, private readonly level: 'mid' | 'near') {
    this.points = area.cells + 1;
    this.kinds = new Uint8Array(this.points ** 2);
    this.built = new Uint8Array(this.points ** 2);
  }

  file(): ReliefShape {
    return { ...this.area, step: 1, ...this.lines };
  }

  cover(): Uint8Array {
    const made = this.kinds.slice();
    if (this.level === 'near') builtUp(made, this.built, this.points);
    else if (towns) {
      const { x, y, size, cells } = this.area;
      const known = towns;
      const spot = (km: number) => Math.round((km / known.size) * (known.points - 1));
      for (let row = 0, i = 0; row < this.points; row++) for (let col = 0; col < this.points; col++, i++) {
        const [c, r] = [spot(x + (col / cells) * size - known.x), spot(known.y + known.size - y - size + (row / cells) * size)];
        if (made[i] === 0 && c >= 0 && r >= 0 && c < known.points && r < known.points && known.cover[r * known.points + c] === 3) made[i] = 3;
      }
    }
    return made;
  }

  add(spot: TileSpot, body: ArrayBuffer): void {
    if (!body.byteLength) return;
    const { layers } = new VectorTile(new PbfReader(new Uint8Array(body)));
    const { x, y, size, cells } = this.area;
    const k = cells / size;
    const each = (name: string, use: (kind: string, about: Record<string, unknown>, rings: Point[][], place: (p: Point) => Point) => void) => {
      const layer = layers[name];
      if (!layer) return;
      const scale = spot.side / layer.extent;
      const place = ([u, v]: Point): Point => [spot.west + u * scale, spot.north - v * scale];
      for (let i = 0; i < layer.length; i++) {
        const feature = layer.feature(i);
        const rings = feature.loadGeometry().map((ring) => ring.map((p): Point => [p.x, p.y]));
        use(String(feature.properties.class ?? ''), feature.properties, rings, place);
      }
    };
    const cell = ([px, py]: Point): Point => [(px - x) * k, (y + size - py) * k];
    const flat = (ring: Point[], place: (p: Point) => Point) => ring.flatMap((p) => cell(place(p)).map((v) => Math.round(v * 100)));
    const cut = (ring: Point[], extent = 4096): Point[] => ring.map(([u, v]) => [Math.min(Math.max(u, 0), extent), Math.min(Math.max(v, 0), extent)]);
    const spread = (grid: Uint8Array, rings: Point[][], place: (p: Point) => Point, value: number) =>
      fill(grid, this.points, rings.map((ring) => ring.map((p) => cell(place(p)))), value);

    each('landuse', (kind, _, rings, place) => { if (TOWN.has(kind)) spread(this.kinds, rings, place, 3); });
    each('landcover', (kind, _, rings, place) => { if (kind in COVER) spread(this.kinds, rings, place, COVER[kind]!); });
    each('water', (kind, _, rings, place) => {
      if (kind === 'swimming_pool') return;
      spread(this.kinds, rings, place, 4);
      this.lines.waters.push(...rings.map((ring) => flat(cut(ring), place)));
    });
    each('waterway', (kind, about, rings, place) => {
      if (about.brunnel === 'tunnel') return;
      const into = kind === 'river' ? this.lines.rivers : kind === 'stream' && this.level === 'near' ? this.lines.streams : null;
      into?.push(...rings.map((ring) => flat(ring, place)));
    });
    each('transportation', (kind, about, rings, place) => {
      if (about.brunnel === 'tunnel') return;
      const { roads, tracks, rails } = this.lines;
      const into = this.level === 'mid' ? (MAIN.has(kind) ? roads : null)
        : ROADS.has(kind) ? roads : kind === 'track' ? tracks : kind === 'rail' && !about.service ? rails : null;
      into?.push(...rings.map((ring) => flat(ring, place)));
    });
    if (this.level === 'mid') return;

    const churches: Point[] = [];
    each('poi', (kind, _, rings, place) => { if (kind === 'place_of_worship' && rings[0]?.[0]) churches.push(place(rings[0][0])); });
    const layer = layers.building;
    for (let i = 0; layer && i < layer.length; i++) {
      const feature = layer.feature(i);
      const scale = spot.side / layer.extent;
      const high = Math.round(Number(feature.properties.render_height) || 0);
      for (const parts of classifyRings(feature.loadGeometry())) {
        const rings = parts.map((part) => part.map((p): Point => [spot.west + p.x * scale, spot.north - p.y * scale]));
        const ring = rings[0]!;
        const box = boxAround(ring);
        if (!box || box.wide * box.deep < 25e-6) continue;
        // co dlaždice jen přesahuje, přijde celé se sousední
        if (box.x < spot.west || box.x >= spot.west + spot.side || box.y > spot.north || box.y <= spot.north - spot.side) continue;
        const [u, v] = [box.x - x, box.y - y];
        if (u < 0 || v < 0 || u > size || v > size) continue;
        const church = churches.some(([cx, cy]) => Math.hypot(cx - box.x, cy - box.y) < Math.min(Math.max(box.wide / 2, 0.012), 0.03)) && box.wide < 0.11;
        // jednoduchý dům dostane sedlovou střechu, složitý nebo velký svůj skutečný půdorys i s dvory
        const real = rings.reduce((sum, one, i) => (i ? sum - surface(one) : surface(one)), 0);
        if (!church && (box.deep > 0.019 || high > 24 || real < box.wide * box.deep * 0.7)) this.block(rings, box, Math.min(Math.max(high, 4), 130), real);
        else this.houses.push([u * 1000, v * 1000, box.wide * 1000, box.deep * 1000, box.angle, church ? 1 : 0, high].map((n) => Math.round(n * 10) / 10));
        fill(this.built, this.points, [ring.map(cell)], 1);
        const [col, row] = cell([box.x, box.y]).map(Math.round) as Point;
        if (col >= 0 && row >= 0 && col < this.points && row < this.points) this.built[row * this.points + col] = 1;
      }
    }
  }

  /** Hranol nad půdorysem: x, y domu a pak trojúhelníky; hlavička = [x, y, výška, plocha v m², počet bodů], bod = [dx, dy, nahoře, nx, ny]. */
  private block(rings: Point[][], { x, y }: Point2, high: number, real: number): void {
    const loops = rings.map((ring) => {
      const made = ring.map(([px, py]): Point => [(px - x) * 1000, (py - y) * 1000]);
      const [a, b] = [made[0]!, made.at(-1)!];
      return a[0] === b[0] && a[1] === b[1] ? made.slice(0, -1) : made;
    });
    const points: number[] = [];
    loops.forEach((loop, k) => {
      const turn = loop.reduce((sum, [ax, ay], i) => sum + ax * loop[(i + 1) % loop.length]![1] - loop[(i + 1) % loop.length]![0] * ay, 0);
      const out = turn > 0 === (k === 0) ? 1 : -1; // stěny dvora hledí dovnitř
      loop.forEach(([ax, ay], i) => {
        const [bx, by] = loop[(i + 1) % loop.length]!;
        const long = Math.hypot(bx - ax, by - ay) || 1;
        const [nx, ny] = [((by - ay) / long) * out, (-(bx - ax) / long) * out];
        for (const [px, py, up] of [[ax, ay, 0], [bx, by, 0], [bx, by, 1], [ax, ay, 0], [bx, by, 1], [ax, ay, 1]] as const) points.push(px, py, up, nx, ny);
      });
    });
    const flat = loops.flat();
    const holes = loops.slice(0, -1).map(((from) => (loop: Point[]) => (from += loop.length))(0));
    for (const i of earcut(flat.flat(), holes)) points.push(flat[i]![0], flat[i]![1], 1, 0, 0);
    this.blocks.push(x, y, high, real * 1e6, points.length / 5);
    for (const value of points) this.blocks.push(value);
  }

  /** Výška porostu; za hranicí ji ČÚZK nemá, tam rozhodne les na mapě. */
  private tall(at: number, heights: Float32Array, surface: Float32Array): number {
    const known = surface[at]!;
    return Number.isNaN(known) ? (this.kinds[at] === 1 ? 16 : 0) : known - heights[at]!;
  }

  /** Stromy stojí, kde je povrch nad terénem a není tam dům ani voda. */
  trees(heights: Float32Array, surface: Float32Array, share: number): Float32Array {
    const { area: { x, y, size, cells }, points } = this;
    const spots: number[] = [];
    for (let row = 1; row < cells; row++) for (let col = 1; col < cells; col++) {
      const at = row * points + col;
      const tall = this.tall(at, heights, surface);
      if (tall < 3 || tall > 45 || this.kinds[at] === 4) continue;
      if (this.kinds[at] !== 1 && (this.built[at] || this.built[at - 1] || this.built[at + 1] || this.built[at - points] || this.built[at + points])) continue;
      spots.push(at);
    }
    const chance = seeded(Math.round(x * 7 + y));
    const cell = size / cells;
    const found: number[] = [];
    for (const at of spots) if (chance() < share) { // všude stejně hustě, ať není vidět hranice čtverců
      found.push(x + ((at % points) + chance() - 0.5) * cell, y + size - (Math.floor(at / points) + chance() - 0.5) * cell, this.tall(at, heights, surface));
    }
    return new Float32Array(found);
  }
}

// ------------------------------------------------------------ výšky

const globe = (x: number, y: number): Point => {
  const scale = COS50 * 6378.137;
  return [((x / scale) * 180) / Math.PI, ((2 * Math.atan(Math.exp(y / scale)) - Math.PI / 2) * 180) / Math.PI];
};

async function ground(area: Area, stop: AbortSignal): Promise<Float32Array> {
  if (area.size > 20) return world(area, 9);
  const own = await czech('dmr5g', area).catch(() => null);
  stop.throwIfAborted();
  if (!own) return world(area, 12);
  if (own.every((value) => !Number.isNaN(value))) return own;
  const wide = await world(area, 12); // za hranicí ČÚZK nemá nic
  return own.map((value, i) => (Number.isNaN(value) ? wide[i]! : value));
}

/** Povrch i se stromy a domy; bez něj porostou stromy podle lesů na mapě. */
async function canopy(area: Area): Promise<Float32Array | null> {
  const found = await czech('dmp1g', area).catch(() => null);
  return found?.some((value) => !Number.isNaN(value)) ? found : null;
}

async function czech(service: 'dmr5g' | 'dmp1g', { x, y, size, cells }: Area): Promise<Float32Array | null> {
  if (![0, 0.5, 1].some((u) => [0, 0.5, 1].some((v) => inCzechia(globe(x + u * size, y + v * size))))) return null;
  const half = size / cells / 2; // hodnoty patří do rohů buněk
  const box = [x - half, y - half, x + size + half, y + size + half].map((v) => Math.round((v * 1000) / COS50)).join(',');
  const points = cells + 1;
  const url = `${CUZK}/${service}/ImageServer/exportImage?bbox=${box}&bboxSR=3857&imageSR=3857&size=${points},${points}&format=lerc&lercVersion=2`
    + '&compressionTolerance=0.3&pixelType=F32&interpolation=RSP_BilinearInterpolation&f=image';
  lerc ??= Lerc.load({ locateFile: () => wasm });
  const [body] = await Promise.all([piece(url, url, 3000, 2), lerc]);
  const { pixels, mask, width, height } = Lerc.decode(body);
  if (width !== points || height !== points) return null;
  return Float32Array.from(pixels[0]!, (value, i) => ((mask && !mask[i]) || value < 50 || value > 1700 ? NaN : value));
}

async function world({ x, y, size, cells }: Area, z: number): Promise<Float32Array> {
  const middle: Point = [x + size / 2, y + size / 2];
  const tiles = new Map(await Promise.all(tilesOf({ x: x - 0.2, y: y - 0.2, size: size + 0.4 }, z, middle).map(async (spot) => {
    const url = `${HEIGHTS}/${z}/${spot.x}/${spot.y}.webp`;
    return [`${spot.x}/${spot.y}`, { spot, ...(await decoded(await piece(url, url))) }] as const;
  })));
  const points = cells + 1;
  const made = new Float32Array(points * points);
  const [first] = tiles.values();
  const { side, west, north, x: tx, y: ty } = first!.spot;
  for (let row = 0; row < points; row++) for (let col = 0; col < points; col++) {
    const [u, v] = [(x + (col / cells) * size - west) / side, (north - y - size + (row / cells) * size) / side];
    const tile = tiles.get(`${tx + Math.floor(u)}/${ty + Math.floor(v)}`);
    if (!tile?.wide) continue; // moře
    made[row * points + col] = between(tile.values, tile.wide, tile.wide, (u - Math.floor(u)) * tile.wide - 0.5, (v - Math.floor(v)) * tile.wide - 0.5);
  }
  return made;
}

/** Výšky zapsané do barev obrázku (Terrarium). */
async function decoded(body: ArrayBuffer): Promise<{ values: Float32Array; wide: number }> {
  if (!body.byteLength) return { values: new Float32Array(0), wide: 0 };
  const image = await createImageBitmap(new Blob([body]), { colorSpaceConversion: 'none', premultiplyAlpha: 'none' });
  const ctx = new OffscreenCanvas(image.width, image.height).getContext('2d', { willReadFrequently: true })!;
  ctx.drawImage(image, 0, 0);
  const { data } = ctx.getImageData(0, 0, image.width, image.height);
  const values = new Float32Array(image.width * image.height);
  for (let i = 0; i < values.length; i++) values[i] = data[i * 4]! * 256 + data[i * 4 + 1]! + data[i * 4 + 2]! / 256 - 32768;
  return { values, wide: image.width };
}
