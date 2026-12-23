// Pohled na řeku: přiblížení, let, klepnutí, popisky a pohyb šipkami. Čisté funkce bez DOM.
/** `k` je měřítko vodorovně, `v` svisle; `x`, `y` posun. */
export interface Camera { k: number; v: number; x: number; y: number }
/** Svislé měřítko k vodorovnému. */
export type Stretch = (k: number) => number;
export interface Size { width: number; height: number }
export interface Bounds { left: number; right: number; top: number; bottom: number }

export const toScreen = ({ k, v, x, y }: Camera, wx: number, wy: number) => ({ x: wx * k + x, y: wy * v + y });

/**
 * Řeka je široká a telefon vysoký: v celkovém pohledu se roky roztáhnou, ať vyplní výšku, a s přibližováním se zase
 * stahují, ať jsou u čitelných jmen vidět i rodiče a děti.
 */
export function stretchFor(bounds: Bounds, room: Size): { least: number; stretch: Stretch } {
  const NEAR = 0.6, MOST = 2.6;
  const width = bounds.right - bounds.left, height = bounds.bottom - bounds.top;
  const least = Math.min(NEAR, room.width / width, room.height / height);
  if (least === NEAR) return { least, stretch: (k) => k };
  const whole = Math.min(NEAR * 0.95, least * Math.min(MOST, Math.max(1, room.height / (height * least))));
  const power = Math.log(whole / NEAR) / Math.log(least / NEAR);
  return { least, stretch: (k) => (k < NEAR ? NEAR * (k / NEAR) ** power : k) };
}

/** Celý obdélník doprostřed volného místa; `edges` je kraj zakrytý ovládáním. */
export function fitCamera(bounds: Bounds, view: Size, edges: Bounds, most: number, stretch: Stretch = (k) => k): Camera {
  const width = view.width - edges.left - edges.right, height = view.height - edges.top - edges.bottom;
  const tall = bounds.bottom - bounds.top;
  let k = Math.min(most, width / (bounds.right - bounds.left));
  if (stretch(k) * tall > height + 1e-9) { // svislé měřítko s vodorovným jen roste, stačí půlit
    let low = 0;
    for (let i = 0; i < 40; i++) {
      const middle = (low + k) / 2;
      if (stretch(middle) * tall > height) k = middle; else low = middle;
    }
    k = low;
  }
  const v = stretch(k);
  return {
    k, v,
    x: edges.left + width / 2 - (k * (bounds.left + bounds.right)) / 2,
    y: edges.top + height / 2 - (v * (bounds.top + bounds.bottom)) / 2,
  };
}

/** Přiblížení k místu na obrazovce; to místo zůstane pod prstem. */
export function zoomCamera(
  camera: Camera, factor: number, sx: number, sy: number, [least, most]: [number, number], stretch: Stretch = (k) => k,
): Camera {
  const k = Math.min(most, Math.max(least, camera.k * factor));
  const v = stretch(k);
  return { k, v, x: sx - (sx - camera.x) * (k / camera.k), y: sy - (sy - camera.y) * (v / camera.v) };
}

/** Posun; kraj řeky nejde odtáhnout za střed obrazovky. */
export function moveCamera(camera: Camera, dx: number, dy: number, bounds: Bounds, view: Size): Camera {
  const keep = (value: number, from: number, to: number, size: number) =>
    Math.min(size / 2 - from, Math.max(size / 2 - to, value));
  const { k, v } = camera;
  return {
    k, v,
    x: keep(camera.x + dx, bounds.left * k, bounds.right * k, view.width),
    y: keep(camera.y + dy, bounds.top * v, bounds.bottom * v, view.height),
  };
}

/** Let mezi dvěma pohledy, `t` od 0 do 1: rozjezd a dojezd, přiblížení rovnoměrné pro oko. */
export function flight(from: Camera, to: Camera, view: Size, t: number, stretch: Stretch = (k) => k): Camera {
  if (t <= 0) return from;
  if (t >= 1) return to;
  const s = t * t * (3 - 2 * t);
  const k = from.k * (to.k / from.k) ** s;
  const v = stretch(k);
  const center = (c: Camera) => ({ x: (view.width / 2 - c.x) / c.k, y: (view.height / 2 - c.y) / c.v });
  const [a, b] = [center(from), center(to)];
  // střed se posouvá podle měřítka, jinak by se při přibližování cíl nejdřív rozutekl do strany
  const part = Math.abs(1 / to.k - 1 / from.k) < 1e-9 ? s : (1 / k - 1 / from.k) / (1 / to.k - 1 / from.k);
  return {
    k, v,
    x: view.width / 2 - k * (a.x + (b.x - a.x) * part), y: view.height / 2 - v * (a.y + (b.y - a.y) * part),
  };
}

export function nearestPoint<P extends { sx: number; sy: number }>(points: Iterable<P>, sx: number, sy: number, reach: number): P | null {
  let best: P | null = null, distance = reach;
  for (const point of points) {
    const d = Math.hypot(point.sx - sx, point.sy - sy);
    if (d <= distance) { best = point; distance = d; }
  }
  return best;
}

const apart = (a: Bounds, b: Bounds) => a.right <= b.left || a.left >= b.right || a.bottom <= b.top || a.top >= b.bottom;

/** Popisky podle důležitosti: další se napíše, jen když nezakryje žádný dřívější; `shy` navíc ani žádnou překážku. */
export function placeLabels<B extends Bounds & { shy?: boolean }>(boxes: Iterable<B>, obstacles: Bounds[] = []): B[] {
  const placed: B[] = [];
  for (const box of boxes) {
    if (placed.every((other) => apart(box, other)) && (!box.shy || obstacles.every((other) => apart(box, other)))) placed.push(box);
  }
  return placed;
}

export interface Neighbors { x: number; y: number; up: string[]; down: string[] }
export type Direction = 'up' | 'down' | 'left' | 'right';

/** Kam vede šipka: nahoru k rodiči, dolů k nejstaršímu dítěti, do stran k nejbližšímu ze stejné doby. */
export function neighbor(people: ReadonlyMap<string, Neighbors>, id: string, direction: Direction): string | null {
  const from = people.get(id)!;
  const place = (other: string) => people.get(other)!;
  if (direction === 'up') return [...from.up].sort((a, b) => place(a).x - place(b).x)[0] ?? null;
  if (direction === 'down') return [...from.down].sort((a, b) => place(a).y - place(b).y)[0] ?? null;
  const side = direction === 'left' ? -1 : 1;
  let best: string | null = null, price = Infinity;
  for (const [other, { x, y }] of people) {
    const ahead = (x - from.x) * side, off = Math.abs(y - from.y);
    if (ahead <= 0 || off > 15) continue;
    if (ahead + off / 5 < price) { best = other; price = ahead + off / 5; }
  }
  return best;
}

export type Era = 'before' | 'alive' | 'after';
/** Kdo v daném roce žil; bez známého úmrtí se počítá 60 let. Žijící podle generace, datum narození
 * řeka nezná (`null` = dnes). */
export function eraOf(person: { living: boolean; y: number; died?: number | null }, year: number | null): Era {
  // o kom nevíme, že zemřel, platí za žijícího; sto let po svém roce ale v řece už nežije
  if (person.living && (year ?? new Date().getFullYear()) > person.y + 105) return 'after';
  if (year === null) return person.living ? 'alive' : 'after';
  if (year < person.y) return 'before';
  if (person.living) return 'alive';
  return year <= (person.died ?? person.y + 60) ? 'alive' : 'after';
}
