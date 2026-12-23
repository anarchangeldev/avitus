// Pohyb pohledu nad krajinou, bez kreslení. Vzdálenosti v km, úhly v radiánech.
export interface View {
  x: number; // kam se díváme
  y: number;
  dist: number; // jak zdaleka
  turn: number; // 0 = sever nahoře
  tilt: number; // 0 = kolmo dolů
}

export const NEAR = 0.9;
export const FAR = 1500;
const STEEPEST = 1.33;
const BEND = 1.3; // jak ochotně let stoupá (van Wijk a Nuij: Smooth and efficient zooming and panning)

const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), high);
const mix = (a: number, b: number, t: number) => a + (b - a) * t;
const smooth = (t: number) => t * t * t * (t * (6 * t - 15) + 10);

/** Nejmenší otočení z jednoho směru do druhého. */
export function turned(from: number, to: number): number {
  const full = 2 * Math.PI;
  return ((((to - from + Math.PI) % full) + full) % full) - Math.PI;
}

export const tiltFor = (dist: number): number => mix(1.16, 0.42, clamp(Math.log(dist / 3) / Math.log(250), 0, 1));

export const settle = (view: View, { x, y, size }: { x: number; y: number; size: number }): View => ({
  x: clamp(view.x, x, x + size), y: clamp(view.y, y, y + size), dist: clamp(view.dist, NEAR, FAR),
  turn: view.turn, tilt: clamp(view.tilt, 0, STEEPEST),
});

interface Area { x: number; y: number; size: number }

/** Jak nízko se dá nad místem sletět: bez podrobné krajiny by zblízka byla jen rozmazaná země. Přechody jsou plynulé. */
export function lowest(near: Area[], mid: Area[], x: number, y: number): number {
  const off = (areas: Area[]) => Math.min(Infinity, ...areas.map((area) =>
    Math.max(Math.abs(x - area.x - area.size / 2), Math.abs(y - area.y - area.size / 2)) / area.size));
  const rise = (value: number, from: number, to: number) => clamp((value - from) / (to - from), 0, 1);
  const between = (low: number, high: number, t: number) => low * (high / low) ** t;
  return between(NEAR, between(10, 60, rise(off(mid), 0.3, 0.49)), rise(off(near), 0.22, 0.48));
}

export interface Flight {
  seconds: number;
  at(t: number): View; // t od 0 do 1
}

export function flight(from: View, to: View): Flight {
  const [dx, dy] = [to.x - from.x, to.y - from.y];
  const way = Math.hypot(dx, dy);
  const turn = turned(from.turn, to.turn);
  let length: number;
  let path: (s: number) => { share: number; dist: number };
  if (way < 1e-3 * from.dist) {
    length = Math.abs(Math.log(to.dist / from.dist)) / BEND;
    path = (s) => ({ share: length ? s / length : 1, dist: from.dist * (to.dist / from.dist) ** (length ? s / length : 1) });
  } else {
    const k = BEND ** 2;
    const rise = (dist: number, sign: number) => {
      const b = (to.dist ** 2 - from.dist ** 2 + sign * k ** 2 * way ** 2) / (2 * dist * k * way);
      return Math.log(Math.sqrt(b * b + 1) - b);
    };
    const [r0, r1] = [rise(from.dist, 1), rise(to.dist, -1)];
    length = (r1 - r0) / BEND;
    path = (s) => ({
      share: (from.dist / (k * way)) * (Math.cosh(r0) * Math.tanh(BEND * s + r0) - Math.sinh(r0)),
      dist: (from.dist * Math.cosh(r0)) / Math.cosh(BEND * s + r0),
    });
  }
  const spin = Math.abs(turn) + Math.abs(to.tilt - from.tilt);
  return {
    seconds: length + spin < 1e-3 ? 0 : clamp(1.1 + length * 0.55 + spin * 0.3, 1.1, 5.5),
    at(t) {
      if (t <= 0) return { ...from };
      if (t >= 1) return { ...to, turn: from.turn + turn };
      const e = smooth(t);
      const { share, dist } = path(e * length);
      return { x: from.x + dx * share, y: from.y + dy * share, dist, turn: from.turn + turn * e, tilt: tiltFor(dist) + mix(from.tilt - tiltFor(from.dist), to.tilt - tiltFor(to.dist), e) };
    },
  };
}

export interface LabelBox {
  x: number; // střed
  y: number;
  width: number;
  height: number;
}

/** Které popisky ukázat, když jsou seřazené od nejdůležitějšího. */
export function freeLabels(boxes: LabelBox[]): boolean[] {
  const taken: LabelBox[] = [];
  return boxes.map((box) => {
    const free = !taken.some((other) =>
      Math.abs(other.x - box.x) < (other.width + box.width) / 2 && Math.abs(other.y - box.y) < (other.height + box.height) / 2);
    if (free) taken.push(box);
    return free;
  });
}
