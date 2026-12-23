// Objednávky u pomocníka na pozadí.
import type { Point } from './shapes.ts';
import type { Order, Part, Towns } from './worker.ts';

export type Piece = Exclude<Part, { error: string }>;

const TREES = 0.3; // stromů na jednu buňku lesa
const TREES_SMALL = 0.12;

/** Umí to prohlížeč? Starší ukáže jen připravené obce. */
export const able = (): boolean => typeof Worker !== 'undefined' && typeof OffscreenCanvas !== 'undefined' && typeof createImageBitmap !== 'undefined';

const small = (): boolean => matchMedia('(pointer: coarse)').matches;

interface Helper { worker: Worker; orders: Map<number, { take: (piece: Piece) => void; fail: (error: Error) => void }> }

let helpers: Helper[] = [];
let towns: Towns | null = null;
let count = 0;

/** Hrubá mapa zástavby, kterou web už má; pohled z výšky ji z dlaždic nezjistí. */
export function setTowns(known: Towns): void {
  towns = known;
}

function start(): Helper {
  const helper: Helper = { worker: new Worker(new URL('./worker.ts', import.meta.url), { type: 'module' }), orders: new Map() };
  helper.worker.onmessage = ({ data }: MessageEvent<Part>) => {
    const order = helper.orders.get(data.id);
    helper.orders.delete(data.id);
    if ('error' in data) order?.fail(new Error(data.error));
    else order?.take(data);
  };
  helper.worker.onerror = (event) => {
    helpers = helpers.filter((other) => other !== helper);
    helper.orders.forEach(({ fail }) => fail(new Error(event.message || 'pomocník se nespustil')));
    helper.worker.terminate();
  };
  if (towns) helper.worker.postMessage({ towns });
  helpers.push(helper);
  return helper;
}

/** Nejméně zaneprázdněný pomocník; víc jich pracuje naráz. */
function free(): Helper {
  const most = small() ? 2 : Math.min(Math.max((navigator.hardwareConcurrency || 4) - 2, 1), 4);
  const idle = helpers.find(({ orders }) => !orders.size);
  if (idle) return idle;
  return helpers.length < most ? start() : helpers.reduce((a, b) => (b.orders.size < a.orders.size ? b : a));
}

/** Složí čtverec mřížky; `stop` ho odvolá, když už ho nikdo nechce. */
export function squareAt(name: string, focus: Point, stop: AbortSignal): Promise<Piece> {
  const [, level, i, j] = /^(mid|near)-(-?\d+)-(-?\d+)$/.exec(name)!;
  const id = ++count;
  const { worker, orders } = free();
  return new Promise((take, fail) => {
    orders.set(id, { take, fail });
    worker.postMessage({ id, level: level as Order['level'], i: Number(i), j: Number(j), focus, trees: small() ? TREES_SMALL : TREES } satisfies Order);
    stop.addEventListener('abort', () => { if (orders.has(id)) worker.postMessage({ drop: id }); });
  });
}
