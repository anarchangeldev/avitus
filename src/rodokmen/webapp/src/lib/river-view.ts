// Řeka rodu v prohlížeči: kreslení na plátno, ovládání a karta. Rozmístění přijde hotové, pravidla jsou v river-camera.ts
// a kin-path.ts. Obsah plátna čtečce řekne živý text a karta, klávesnice chodí po lidech šipkami.
import type { Milestone, Tree, TreePerson } from '../generated/site-data';
import { escapeHtml as esc, fold, href } from './format.ts';
import { bloodline, kinGraph, type KinPath, kinPath } from './kin-path.ts';
import { plural } from './labels.ts';
import { ancestorIds, ownAncestors } from './personal.ts';
import { linesOf, type River, riverLayout, type RiverStream } from './river.ts';
import {
  type Bounds, type Camera, type Direction, type Era, eraOf, fitCamera, flight, moveCamera, nearestPoint, neighbor,
  placeLabels, stretchFor, toScreen, zoomCamera,
} from './river-camera.ts';
import { type PosterPerson, posterSvg, treeOf } from './river-poster.ts';
import type { Personal, Viewer } from './viewer.ts';

const CELL = 72; // šířka člověka v řece; výška roku je zvolená tak, aby se pod kolečko vešlo celé jméno
const YEAR = 7.5;
const RADIUS = 17;
const MOST = 2.4;
const SMALL_STREAM = 4; // menší rody barvu nemají, jinak by řeka hrála všemi barvami
const YEARS_WIDTH = 40; // letopočty vlevo
const PLAY_MS = 16000;
const COLORS = ['#4fa79b', '#c0604a', '#93a145', '#5b7fae', '#a57b4f', '#a5668f', '#5f9e6a', '#c2a13a', '#7b78b8', '#78909c'];
const QUIET = '#b9ac98';
const GOLD = '#e0952f';
const SERIF = "Georgia, 'Times New Roman', serif";
const SANS = "system-ui, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif";

interface Point extends TreePerson {
  x: number; y: number; wx: number; wy: number; sx: number; sy: number;
  up: string[]; down: string[]; mates: string[]; died: number | null; estimated: boolean; stream: RiverStream; color: string;
  short: [string, string];
}
interface Family { parents: Point[]; children: { point: Point; sure: boolean }[]; jx: number; jy: number }
interface Look { alpha: number; strong: boolean }
type Label = Bounds & { lines: string[]; x: number; size: number; font: string; color: string; alpha: number; shy: boolean };

export async function showRiver(
  root: HTMLElement, viewer: Viewer | null, personal: Personal | null, onPerson: (id: string | null) => void,
): Promise<void> {
  const [{ tree }, river] = await Promise.all([root.dataset.tree!, root.dataset.river!].map(async (url) => {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`${url}: ${response.status}`);
    return response.json();
  })) as [{ tree: Tree }, River & { photos: Record<string, string>; history: Milestone[] }];
  const find = <E extends HTMLElement>(selector: string) => root.querySelector<E>(selector)!;
  const stage = find('.river-stage'), canvas = find<HTMLCanvasElement>('canvas'), card = find('.river-card');
  const ctx = canvas.getContext('2d')!;
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)');
  const phone = window.matchMedia('(max-width: 760px)');

  // --- lidé a rodiny ------------------------------------------------------------------------------------------------
  const kin = kinGraph(tree);
  const colorOf = streamColors(river.streams);
  const place = new Map(river.points.map((point) => [point.id, point]));
  const people = new Map<string, Point>(tree.persons.map((person) => {
    const { x, y, stream } = place.get(person.id)!;
    return [person.id, {
      ...person, ...kin.get(person.id)!, x, y, wx: x * CELL, wy: y * YEAR, sx: 0, sy: 0,
      died: deathOf(person), estimated: !person.living && (/^(†|žil)/.test(person.years) || !/\d{4}/.test(person.years)),
      stream: river.streams[stream]!, color: colorOf[stream]!, short: shortName(person),
    }];
  }));
  const all = [...people.values()];
  const families = familiesOf(people, tree);
  const bounds: Bounds = {
    left: Math.min(...all.map((p) => p.wx)) - CELL * 0.7, right: Math.max(...all.map((p) => p.wx)) + CELL * 0.7,
    top: Math.min(...all.map((p) => p.wy)) - YEAR * 8, bottom: Math.max(...all.map((p) => p.wy)) + YEAR * 12,
  };
  const first = Math.min(...all.map((p) => p.y)), today = new Date().getFullYear();

  // Od koho se řeka počítá: divák; v „přehledu“, kde žijící jméno nemá, jeho nejbližší předek; jinak hlavní osoba.
  const self = viewer?.person && people.has(viewer.person) ? viewer.person : null;
  const own = self ? null : ownAncestors(personal, new Set(people.keys()));
  const nearest = own?.filter((slot) => slot.person.id !== null).sort((a, b) => a.number - b.number)[0]?.person.id ?? null;
  const start = self ?? nearest ?? tree.root;
  const line = own && nearest ? ancestorIds(own) : bloodline(kin, start).ancestors.add(start);
  const homeButton = find('[data-act="home"]');
  homeButton.textContent = self ? 'Já' : nearest ? 'Moji předci' : 'Na začátek';
  /** Kolik známých předků nad člověkem je: podle toho je proud široký. */
  const flow = new Map(all.map((p) => [p.id, line.has(p.id) ? 1 + bloodline(kin, p.id).ancestors.size : 0]));

  // --- stav ---------------------------------------------------------------------------------------------------------
  const params = new URLSearchParams(location.search);
  let selected: string | null = null;
  let way: { from: string; to: string; path: KinPath } | null = null;
  let picking: string | null = null; // od koho se hledá příbuznost
  let lit: Set<string> | null = null;
  let shownLines = new Set<string>(); // rody vybrané nad řekou
  let year: number | null = null;
  let view = { width: 1, height: 1 };
  const room = () => ({ width: view.width - YEARS_WIDTH, height: view.height });
  let { least, stretch } = stretchFor(bounds, room());
  let camera: Camera = { k: 1, v: 1, x: 0, y: 0 };
  let hovered: string | null = null;
  /** Portréty; než se načtou, a když se nenačtou, zůstanou iniciály. */
  const photos = new Map(Object.entries(river.photos).map(([id, url]) => {
    const image = new Image();
    image.addEventListener('load', () => redraw());
    image.src = url;
    return [id, image];
  }));

  const css = getComputedStyle(document.documentElement);
  const token = (name: string) => css.getPropertyValue(name).trim();
  const tokens = () => ['--bg', '--paper', '--ink', '--muted'].map(token) as [string, string, string, string];
  let [paper, white, ink, muted] = tokens();
  document.addEventListener('vzhled', () => { [paper, white, ink, muted] = tokens(); redraw(); });

  // --- pohled -------------------------------------------------------------------------------------------------------
  /** Místo, které na plátně nezakrývá karta. */
  function edges(): Bounds {
    const edge = { left: 14, right: 14, top: 14, bottom: 14 };
    if (card.hidden) return edge;
    const [box, own] = [stage.getBoundingClientRect(), card.getBoundingClientRect()];
    if (phone.matches) edge.bottom += Math.min(box.height * 0.6, Math.max(0, box.bottom - own.top));
    else edge.right += own.width + 10;
    return edge;
  }
  const whole = () => fitCamera(bounds, view, { left: YEARS_WIDTH, right: 0, top: 0, bottom: 0 }, 1, stretch);
  const reading = () => (phone.matches ? 1.1 : 1);
  function around(ids: Iterable<string>, most: number): Camera {
    const points = [...ids].map((id) => people.get(id)!);
    return fitCamera({
      left: Math.min(...points.map((p) => p.wx)) - CELL * 0.8, right: Math.max(...points.map((p) => p.wx)) + CELL * 0.8,
      top: Math.min(...points.map((p) => p.wy)) - YEAR * 6, bottom: Math.max(...points.map((p) => p.wy)) + YEAR * 10,
    }, view, edges(), most, stretch);
  }
  /** Člověk s nejbližší rodinou; když je moc roztažená, on sám doprostřed volného místa. Jména zůstanou čitelná. */
  function near(id: string): Camera {
    const { wx, wy, up, down, mates } = people.get(id)!;
    const family = around([id, ...up, ...down, ...mates], reading());
    if (family.k >= 0.55) return family;
    const k = 0.7;
    const { left, right, top, bottom } = edges();
    const v = stretch(k);
    return { k, v, x: (left + view.width - right) / 2 - wx * k, y: (top + view.height - bottom) / 2 - wy * v };
  }

  let frame = 0, moving: { from: Camera; to: Camera; since: number; time: number } | null = null;
  const redraw = () => { frame ||= requestAnimationFrame(tick); };
  /** Kam kamera letí; změna velikosti uprostřed letu cíl spočítá znovu. */
  let aim: (() => Camera) | null = null;
  function flyToward(target: () => Camera): void { flyTo(target()); aim = moving && target; }
  function flyTo(to: Camera): void {
    aim = null;
    const far = Math.abs(Math.log(to.k / camera.k)) + Math.hypot(to.x - camera.x, to.y - camera.y) / 4000;
    if (calm.matches || far < 0.001) { moving = null; camera = to; return redraw(); }
    moving = { from: camera, to, since: performance.now(), time: Math.min(1100, 450 + far * 250) };
    redraw();
  }
  function tick(now: number): void {
    frame = 0;
    if (moving) {
      const t = Math.min(1, Math.max(0, (now - moving.since) / moving.time));
      camera = flight(moving.from, moving.to, view, t, stretch);
      if (t === 1) moving = null;
    }
    if (playing) advance(now);
    draw();
    if (moving || playing) redraw();
  }
  function zoom(factor: number, sx = view.width / 2, sy = view.height / 2): void {
    moving = null;
    camera = moveCamera(zoomCamera(camera, factor, sx, sy, [least * 0.9, MOST], stretch), 0, 0, bounds, view);
    redraw();
  }

  // --- kreslení -----------------------------------------------------------------------------------------------------
  const widths = new Map<string, number>();
  function measure(text: string, font: string): number {
    const key = font + text;
    let width = widths.get(key);
    if (width === undefined) {
      ctx.font = font;
      widths.set(key, (width = ctx.measureText(text).width));
    }
    return width;
  }
  function lookOf(p: Point): Look {
    const era: Era = year === null ? 'alive' : eraOf(p, year);
    const time = era === 'before' ? 0.05 : era === 'after' ? 0.3 : 1;
    return { alpha: time * (lit && !lit.has(p.id) ? 0.16 : 1), strong: lit ? lit.has(p.id) : line.has(p.id) };
  }

  function draw(): void {
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const { width, height } = view;
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.globalAlpha = 1;
    ctx.fillStyle = paper;
    ctx.fillRect(0, 0, width, height);
    for (const p of all) Object.assign(p, screenOf(p));
    const { names, heads } = layLabels();
    drawYears();
    drawHistory(camera.k < 0.35 ? names : [...names, ...heads]); // zdálky jsou lidé jen tečky
    drawStreams();
    if (way) drawWay(way.path, way.from);
    if (year !== null) drawNow(year);
    for (const p of all) if (p.sx > -40 && p.sx < width + 40 && p.sy > -40 && p.sy < height + 40) drawPerson(p);
    drawLabels(names);
    drawYearNames(names.filter((name) => name.alpha > 0.5));
  }
  const screenOf = (p: Point) => { const { x, y } = toScreen(camera, p.wx, p.wy); return { sx: x, sy: y }; };
  const lineY = (at: number) => at * YEAR * camera.v + camera.y;
  const yearStep = () => [10, 25, 50].find((step) => step * YEAR * camera.v > 34) ?? 100;

  function drawYears(): void {
    const step = yearStep();
    for (let at = Math.floor((first - 100) / step) * step; at < today + 60; at += step) {
      if (Math.round(at / step) % 2) continue;
      const top = lineY(at);
      if (top > view.height || top + step * YEAR * camera.v < 0) continue;
      ctx.fillStyle = mix(paper, ink, 0.05);
      ctx.fillRect(0, top, view.width, step * YEAR * camera.v);
    }
  }
  /** Co se kdy stalo, jen kde to nekryje jméno ani člověka. */
  function drawHistory(taken: Bounds[]): void {
    if (phone.matches && (camera.k < 0.35 || lit)) return; // na telefonu by překážely
    const font = `italic 13px ${SERIF}`, right = view.width - edges().right + 4;
    const events = river.history.filter(({ year: at }) => at >= first).map(({ year: at, text }) => {
      const y = lineY(at), line = `${at} ${text}`;
      return { line, y, left: right - measure(line, font), right, top: y - 8, bottom: y + 8, shy: true };
    });
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    ctx.font = font;
    ctx.fillStyle = muted;
    ctx.globalAlpha = 0.65;
    for (const { line, y } of placeLabels(events, taken)) ctx.fillText(line, right, y);
    ctx.globalAlpha = 1;
  }
  /** Letopočet ustoupí jménu, které zrovna svítí. */
  function drawYearNames(names: { left: number; top: number; bottom: number }[]): void {
    const step = yearStep();
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.lineWidth = 4;
    ctx.lineJoin = 'round';
    ctx.strokeStyle = paper;
    ctx.globalAlpha = 1;
    for (let at = Math.ceil((first - 20) / step) * step; at <= today; at += step) {
      const y = lineY(at);
      if (y < 8 || y > view.height - 8 || names.some((name) => name.left < 40 && name.top < y + 8 && name.bottom > y - 8)) continue;
      ctx.font = `${at % 100 ? '13px' : 'bold 15px'} ${SERIF}`;
      ctx.fillStyle = at % 100 ? muted : ink;
      ctx.strokeText(String(at), 8, y);
      ctx.fillText(String(at), 8, y);
    }
  }
  function drawNow(at: number): void {
    const y = lineY(at);
    ctx.globalAlpha = 0.9;
    ctx.strokeStyle = GOLD;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(view.width, y);
    ctx.stroke();
  }

  function ribbon(ax: number, ay: number, bx: number, by: number, width: number): void {
    const bend = (by - ay) * 0.5;
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(ax, ay);
    ctx.bezierCurveTo(ax, ay + bend, bx, by - bend, bx, by);
    ctx.stroke();
  }
  /** Šířka proudu od člověka dál: předci podle toho, kolik jich do něj už vtéká. */
  const streamWidth = (p: Point, strong: boolean) =>
    Math.max(strong ? 1.8 : 0.8, camera.k * (strong && line.has(p.id) ? 6 + 2.6 * Math.sqrt(flow.get(p.id)!) : strong ? 7 : 4));

  function drawStreams(): void {
    ctx.lineCap = 'round';
    const drawn: { strong: boolean; paint: () => void }[] = [];
    const shown = (strong: boolean) => (way ? 0.3 : strong ? 0.85 : 0.5); // při cestě svítí jen ona
    for (const family of families) {
      const join = toScreen(camera, family.jx, family.jy);
      const looks = family.parents.map(lookOf);
      const sure = family.children.filter((child) => child.sure);
      const strongChild = sure.some(({ point }) => lookOf(point).strong);
      family.parents.forEach((parent, i) => {
        const strong = looks[i]!.strong && (strongChild || !sure.length);
        const alpha = Math.min(looks[i]!.alpha, Math.max(...family.children.map(({ point }) => lookOf(point).alpha), sure.length ? 0 : 1));
        drawn.push({ strong, paint: () => {
          if (!sure.length && family.children.length) return;
          ctx.globalAlpha = alpha * shown(strong);
          ctx.strokeStyle = parent.color;
          if (family.parents.length === 2) ribbon(parent.sx, parent.sy, join.x, join.y, streamWidth(parent, strong));
        } });
      });
      for (const { point: child, sure: known } of family.children) {
        const look = lookOf(child);
        const strong = known && look.strong && looks.some((parent) => parent.strong);
        const alpha = Math.min(look.alpha, Math.max(...looks.map((parent) => parent.alpha)));
        const father = family.parents.find((parent) => parent.stream === child.stream) ?? family.parents[0]!;
        drawn.push({ strong, paint: () => {
          ctx.globalAlpha = alpha * shown(strong);
          ctx.strokeStyle = known ? father.color : QUIET;
          ctx.setLineDash(known ? [] : [5, 5]);
          const from = family.parents.length === 2 ? join : { x: father.sx, y: father.sy };
          ribbon(from.x, from.y, child.sx, child.sy, known ? streamWidth(child, strong) : 1.5);
          ctx.setLineDash([]);
        } });
      }
    }
    drawn.sort((a, b) => Number(a.strong) - Number(b.strong)).forEach(({ paint }) => paint());
  }
  /** Cesta mezi dvěma lidmi po stejných proudech, jen zlatě a nahoře. */
  function drawWay({ steps }: KinPath, from: string): void {
    const ids = [from, ...steps.map((step) => step.id)];
    const lines = ids.slice(1).map((id, i) => [people.get(ids[i]!)!, people.get(id)!] as const);
    for (const [color, extra] of [[white, 5], [GOLD, 0]] as const) {
      ctx.globalAlpha = 1;
      ctx.strokeStyle = color;
      const width = Math.max(3.5, 8 * camera.k) + extra;
      for (const [a, b] of lines) {
        const [above, below] = a.down.includes(b.id) ? [a, b] : b.down.includes(a.id) ? [b, a] : [null, null];
        const family = above && families.find((f) => f.parents.includes(above) && f.children.some((c) => c.point === below && c.sure));
        if (!above || !family) { ribbon(a.sx, a.sy, b.sx, b.sy, width); continue; }
        if (family.parents.length === 2) {
          const join = toScreen(camera, family.jx, family.jy);
          ribbon(above.sx, above.sy, join.x, join.y, width);
          ribbon(join.x, join.y, below.sx, below.sy, width);
        } else ribbon(above.sx, above.sy, below.sx, below.sy, width);
      }
    }
  }

  function drawPerson(p: Point): void {
    const { alpha, strong } = lookOf(p);
    const special = p.id === selected || way?.from === p.id || way?.to === p.id;
    const r = Math.max(strong ? 3.2 : 2.1, RADIUS * camera.k * (strong ? 1.1 : 0.95)) * (special ? 1.15 : 1);
    ctx.globalAlpha = alpha;
    const shape = (radius: number) => {
      ctx.beginPath();
      if (p.sex === 'M' && typeof ctx.roundRect !== 'function') (ctx as CanvasRenderingContext2D).rect(p.sx - radius * 0.9, p.sy - radius * 0.9, radius * 1.8, radius * 1.8); // starší iPhone
      else if (p.sex === 'M') ctx.roundRect(p.sx - radius * 0.9, p.sy - radius * 0.9, radius * 1.8, radius * 1.8, radius * 0.38);
      else ctx.arc(p.sx, p.sy, radius, 0, 2 * Math.PI);
    };
    if (special || p.id === hovered || p.id === start) {
      shape(r + Math.max(2.5, 4 * camera.k));
      ctx.fillStyle = GOLD;
      ctx.fill();
    }
    shape(r + Math.max(0.8, 1.6 * camera.k));
    ctx.fillStyle = paper;
    ctx.fill();
    shape(r);
    ctx.fillStyle = p.living ? white : p.color;
    ctx.fill();
    if (p.living) {
      ctx.lineWidth = Math.max(1.2, 3 * camera.k);
      ctx.strokeStyle = p.color;
      ctx.stroke();
    }
    if (r < 9) return;
    const photo = photos.get(p.id);
    if (photo?.naturalWidth) {
      const side = Math.min(photo.naturalWidth, photo.naturalHeight);
      ctx.save();
      shape(r - Math.max(1, 1.5 * camera.k));
      ctx.clip();
      // výřez jako na kartě: na výšku od horní pětiny, kde bývá obličej
      ctx.drawImage(photo, (photo.naturalWidth - side) / 2, (photo.naturalHeight - side) * 0.2, side, side, p.sx - r, p.sy - r, 2 * r, 2 * r);
      ctx.restore();
      return;
    }
    ctx.fillStyle = ink;
    ctx.font = `600 ${r * 0.8}px ${SANS}`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(initials(p), p.sx, p.sy + r * 0.05);
  }

  /** Která jména se vejdou a kam, a kde stojí lidé. */
  function layLabels(): { names: Label[]; heads: Bounds[] } {
    const { k } = camera;
    const labels: Label[] = [];
    const inside = (p: Point) => p.sx > -60 && p.sx < view.width + 60 && p.sy > -30 && p.sy < view.height + 30;
    const r = Math.max(2.5, RADIUS * k);
    const heads = all.filter((p) => inside(p) && lookOf(p).alpha > 0.1)
      .map((p) => ({ left: p.sx - r, right: p.sx + r, top: p.sy - r, bottom: p.sy + r }));
    const label = (p: Point, lines: string[], size: number, important = false) => {
      const font = `${important ? '600 ' : ''}${size}px ${SANS}`;
      const width = Math.max(...lines.map((text) => measure(text, font)));
      const top = p.sy + Math.max(4, RADIUS * k * 1.12) + 3;
      const height = size * 1.15;
      // roky jen tam, kde pod jménem nikdo nestojí
      const crowded = (rows: number) => heads.some((head) => head.top > p.sy && head.top < top + rows * height && head.left < p.sx + width / 2 && head.right > p.sx - width / 2);
      if (!important && lines.length > 2 && crowded(lines.length)) lines = lines.slice(0, -1);
      const x = Math.min(view.width - width / 2 - 3, Math.max(width / 2 + 3, p.sx));
      labels.push({
        lines, x, size, font, color: ink, alpha: lookOf(p).alpha, shy: !important && !lit?.has(p.id),
        left: x - width / 2 - 1, right: x + width / 2 + 1, top, bottom: top + lines.length * height,
      });
    };
    const text = (p: Point): string[] => {
      const lines = [...(p.id === self ? ['ty'] : []), ...p.short.filter(Boolean)];
      return k > 0.85 && p.years ? [...lines, p.years] : k > 0.42 ? lines : lines.slice(0, 1);
    };
    const size = Math.min(16, Math.max(12, 12.5 * k));
    const chosen = [selected, way?.from, way?.to, hovered].flatMap((id) => (id ? [people.get(id)!] : []));
    for (const p of new Set(chosen)) label(p, [p.id === self ? `${p.name} (ty)` : p.name, ...(p.years ? [p.years] : [])], Math.max(13.5, size), true);
    if (!chosen.includes(people.get(start)!) && start === self) label(people.get(start)!, ['ty'], Math.max(14, size), true);

    if (k < 0.5) {
      for (const stream of river.streams) {
        const head = people.get(stream.head)!;
        if (stream.size < SMALL_STREAM || !stream.label || !inside(head) || head.sx < 10) continue;
        const font = `italic 600 ${stream.size > 12 ? 17 : 14}px ${SERIF}`, height = stream.size > 12 ? 17 : 14;
        const width = measure(stream.label, font);
        const x = Math.min(view.width - width / 2 - 4, Math.max(width / 2 + 44, head.sx)), bottom = head.sy - Math.max(5, RADIUS * k * 1.3);
        labels.push({
          lines: [stream.label], x, size: height, font, color: mix(head.color, ink, 0.55), alpha: lookOf(head).alpha, shy: false,
          left: x - width / 2 - 3, right: x + width / 2 + 3, top: bottom - height * 1.15, bottom,
        });
      }
    }
    if (k > 0.2 || lit) {
      const rank = (p: Point) => (lit?.has(p.id) ? 0 : 2) + (line.has(p.id) ? 0 : 1);
      const rest = all.filter((p) => !chosen.includes(p) && inside(p) && (k > 0.2 || lit?.has(p.id)));
      for (const p of rest.sort((a, b) => rank(a) - rank(b))) label(p, text(p), size);
    }
    return { names: placeLabels(labels.filter((one) => one.alpha > 0.1), heads), heads };
  }
  function drawLabels(placed: Label[]): void {
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    ctx.lineJoin = 'round';
    for (const { lines, x, top, size: height, font, color, alpha } of placed) {
      ctx.font = font;
      lines.forEach((one, i) => {
        const y = top + i * height * 1.15;
        ctx.globalAlpha = Math.min(1, alpha * 1.6) * 0.9;
        ctx.lineWidth = 3.5;
        ctx.strokeStyle = paper;
        ctx.strokeText(one, x, y);
        ctx.globalAlpha = Math.min(1, alpha * 1.6);
        ctx.fillStyle = i > 0 && /\d{4}/.test(one) ? muted : color;
        ctx.fillText(one, x, y);
      });
    }
  }

  // --- výběr a karta ------------------------------------------------------------------------------------------------
  const say = (text: string) => { find('.river-say').textContent = text; };
  const button = (id: string) => `<button type="button" data-id="${esc(id)}">${esc(people.get(id)!.name)}</button>`;
  const yearsText = (p: Point) => p.years || (p.estimated ? `kolem ${Math.round(p.y / 10) * 10} (odhad)` : '');
  const named = (p: Point) => !(p.living && document.body.dataset.edition === 'prehled');
  const relation = (p: Point) => (p.id === self ? 'To jsi ty' : personal?.relations[p.id] ?? '');

  function save(): void {
    // políčka bez jména mají v každém vydání jiné číslo, do adresy nepatří
    const lasting = (id: string | null | undefined) => (id?.startsWith('os-') ? id : null);
    const next = new URLSearchParams({ zobrazeni: 'reka' });
    const id = lasting(way?.from ?? selected), to = lasting(way?.to);
    if (id) next.set('id', id);
    if (id && to) next.set('cesta', to);
    history.replaceState(null, '', `?${next}`);
    onPerson(id);
  }
  function select(id: string | null, fly = true): void {
    if (picking && id) return showWay(picking, id);
    showLines([]);
    way = null;
    selected = id;
    if (id) {
      const { ancestors, descendants } = bloodline(kin, id);
      const p = people.get(id)!;
      lit = new Set([id, ...ancestors, ...descendants, ...p.mates]);
      showPerson(p);
      say([p.name, yearsText(p), relation(p)].filter(Boolean).join(', '));
    } else {
      lit = null;
      card.hidden = true;
    }
    save();
    if (id && fly) flyToward(() => near(id)); else redraw();
  }
  function showPerson(p: Point): void {
    const rows = [
      ['Rodiče', p.up], [p.mates.length > 1 ? 'Partneři' : 'Partner', p.mates],
      ['Děti', [...p.down].sort((a, b) => people.get(a)!.y - people.get(b)!.y)],
    ] as const;
    card.innerHTML = `<button type="button" class="close" data-act="close" aria-label="Zavřít">✕</button>
      ${river.photos[p.id] ? `<img class="river-photo" src="${esc(river.photos[p.id]!)}" alt="" />` : ''}
      <h3>${esc(p.name)}</h3>
      <p>${esc(yearsText(p))}</p>
      ${relation(p) ? `<p><span class="chip">${esc(relation(p))}</span></p>` : ''}
      <dl>${rows.filter(([, ids]) => ids.length).map(([name, ids]) => `<dt>${name}</dt><dd>${ids.map(button).join('')}</dd>`).join('')}</dl>
      <div class="actions">
        ${named(p) ? `<a class="btn" href="${esc(href.person(p.id))}">Otevřít kartu</a>` : ''}
${self && p.id !== self ? `<button type="button" data-way="${esc(self)}">Jak souvisí se mnou</button>` : ''}
        <button type="button" data-act="pick">Jak souvisí s…</button>
      </div>`;
    openCard();
  }
  function openCard(): void {
    card.hidden = false;
    card.scrollTop = 0;
    if (!phone.matches || root.classList.contains('big')) return;
    // karta zabere spodek telefonu, tak ať je nad ní řeka, a ne záhlaví stránky
    const top = stage.getBoundingClientRect().top - (document.querySelector('.site-header')?.clientHeight ?? 0) - 10;
    if (top > 0) window.scrollBy({ top, behavior: 'instant' });
  }
  function showWay(from: string, to: string): void {
    picking = null;
    showLines([]);
    find('.river-pick').hidden = true;
    const path = kinPath(kin, from, to);
    const [a, b] = [people.get(from)!, people.get(to)!];
    selected = null;
    const close = '<button type="button" class="close" data-act="close" aria-label="Zavřít">✕</button>';
    if (!path || from === to) {
      way = null;
      lit = new Set([from, to]);
      card.innerHTML = `${close}<h3>Jak spolu souvisí</h3><p>${from === to ? 'To je jeden a tentýž člověk.'
        : `${esc(a.name)} a ${esc(b.name)}: spojení mezi nimi strom nezná.`}</p><div class="actions">${button(from)}${from === to ? '' : button(to)}</div>`;
    } else {
      way = { from, to, path };
      lit = new Set([from, ...path.steps.map((step) => step.id)]);
      const between = path.steps.length - 1;
      const verdict = path.word ? `<b>${esc(path.word)}</b>`
        : `nejsou pokrevní příbuzní, ${between ? `spojuje je ${between} ${between === 1 ? 'člověk' : between < 5 ? 'lidé' : 'lidí'}` : 'jsou partneři'}`;
      const common = path.common.map((id) => people.get(id)!.name).join(' a ');
      card.innerHTML = `${close}<h3>Jak spolu souvisí</h3>
        <p>${esc(a.name)} → ${esc(b.name)}: ${verdict}</p>
        ${common ? `<p class="small muted">${path.common.length > 1 ? 'Společní předci' : 'Společný předek'}: ${esc(common)}</p>` : ''}
        <ol class="river-way"><li>${button(from)}</li>${path.steps.map(({ id, word }) =>
          `<li><button type="button" data-id="${esc(id)}"><small>${esc(word)}</small> ${esc(people.get(id)!.name)}</button></li>`).join('')}</ol>
        <div class="actions"><button type="button" data-swap>Obrátit směr</button></div>`;
      say(`${a.name}, ${b.name}: ${path.word ?? 'nejsou pokrevní příbuzní'}. ${path.steps.map((s) => `${s.word} ${people.get(s.id)!.name}`).join(', ')}`);
    }
    openCard();
    save();
    const steps = lit;
    flyToward(() => around(steps, reading()));
  }

  // --- hledání ------------------------------------------------------------------------------------------------------
  const input = find<HTMLInputElement>('.river-search input'), found = find('.river-search ul');
  const searchable = all.filter(named).map((p) => ({ p, text: fold(`${p.name} ${p.years}`) }));
  let marked = 0;
  function search(): void {
    const words = fold(input.value.trim()).split(/\s+/).filter(Boolean);
    const hits = words.length ? searchable.filter(({ text }) => words.every((word) => text.includes(word)))
      .sort((a, b) => Number(line.has(b.p.id)) - Number(line.has(a.p.id)) || a.p.name.localeCompare(b.p.name, 'cs') || a.p.y - b.p.y) : [];
    marked = 0;
    found.innerHTML = hits.slice(0, 30).map(({ p }) => {
      const parent = p.up.map((id) => people.get(id)!).find(named);
      const about = [yearsText(p), relation(p), !relation(p) && parent ? `rodič: ${parent.name}` : ''].filter(Boolean).join(' · ');
      return `<li role="option" id="river-hit-${esc(p.id)}" data-id="${esc(p.id)}">${esc(p.name)}<span>${esc(about)}</span></li>`;
    }).join('') || (words.length ? '<li aria-disabled="true">Nikdo takový tu není.</li>' : '');
    found.hidden = !words.length;
    input.setAttribute('aria-expanded', String(!found.hidden));
    mark(0);
  }
  function mark(index: number): void {
    const items = [...found.querySelectorAll<HTMLElement>('[data-id]')];
    marked = items.length ? (index + items.length) % items.length : 0;
    items.forEach((item, i) => item.setAttribute('aria-selected', String(i === marked)));
    if (items[marked]) { input.setAttribute('aria-activedescendant', items[marked]!.id); items[marked]!.scrollIntoView({ block: 'nearest' }); }
    else input.removeAttribute('aria-activedescendant');
  }
  function closeSearch(): void {
    found.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
  function take(id: string | undefined): void {
    if (!id) return;
    input.value = '';
    closeSearch();
    input.blur(); // telefon schová klávesnici
    stop(true);
    select(id);
  }
  input.addEventListener('input', search);
  input.addEventListener('focus', search);
  input.addEventListener('blur', () => setTimeout(closeSearch, 150));
  input.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); mark(marked + (event.key === 'ArrowDown' ? 1 : -1)); }
    if (event.key === 'Escape') { input.value = ''; closeSearch(); }
  });
  found.addEventListener('pointerdown', (event) => event.preventDefault());
  found.addEventListener('click', (event) => take((event.target as HTMLElement).closest<HTMLElement>('[data-id]')?.dataset.id));
  find('.river-search').addEventListener('submit', (event) => {
    event.preventDefault();
    take(found.querySelectorAll<HTMLElement>('[data-id]')[marked]?.dataset.id);
  });

  // --- plakát -------------------------------------------------------------------------------------------------------
  const POSTER_TRIES = 300; // předků je málo, uspořádají se hned v prohlížeči
  /** Nakreslí plakát mimo obrazovku a otevře tisk; papír vybere člověk, nebo z toho udělá PDF. */
  async function print(whom: 'all' | 'line'): Promise<void> {
    const chosen = whom === 'all' ? all : all.filter((p) => line.has(p.id));
    const part = whom === 'all' ? tree : treeOf(tree, new Set(chosen.map((p) => p.id)), start);
    const spots = new Map((whom === 'all' ? river : riverLayout(part, [], POSTER_TRIES)).points.map((point) => [point.id, point]));
    const posterPeople = chosen.map((p): PosterPerson => ({
      id: p.id, sex: p.sex, years: p.years, living: p.living, short: p.short, color: p.color, line: p.stream.label,
      x: spots.get(p.id)!.x, year: spots.get(p.id)!.y, flow: flow.get(p.id)!, photo: river.photos[p.id] ?? null,
    }));
    const { svg, wide } = posterSvg(posterPeople, part, whom === 'all' ? 'Řeka rodu' : 'Řeka předků',
      `${posterPeople.length} lidí, první kolem roku ${Math.min(...posterPeople.map((p) => p.year))} · vytištěno ${today}`);
    document.querySelector('.river-poster')?.remove();
    const sheet = document.createElement('div');
    sheet.className = `river-poster ${wide ? 'wide' : 'tall'}`;
    sheet.setAttribute('aria-hidden', 'true');
    sheet.innerHTML = svg;
    document.body.append(sheet);
    document.documentElement.classList.add('river-printing');
    addEventListener('afterprint', () => document.documentElement.classList.remove('river-printing'), { once: true });
    const portraits = posterPeople.flatMap(({ id }) => photos.get(id)?.decode() ?? []); // bez nich by v plakátu byly díry
    await Promise.race([Promise.allSettled(portraits), new Promise((done) => setTimeout(done, 2000))]);
    window.print();
  }

  // --- čas ----------------------------------------------------------------------------------------------------------
  // --- rody ---------------------------------------------------------------------------------------------------------
  const rows = linesOf(river.streams, colorOf, SMALL_STREAM);
  const linesBox = find('.river-lines');
  linesBox.innerHTML = rows.map(({ label, color }) =>
    `<button type="button" data-line="${esc(label)}" aria-pressed="false"><i style="--c:${esc(color)}"></i>${esc(label)}</button>`).join('');
  linesBox.hidden = rows.length < 2;
  function showLines(labels: Iterable<string>): void {
    shownLines = new Set(labels);
    linesBox.querySelectorAll<HTMLElement>('[data-line]').forEach((one) => one.setAttribute('aria-pressed', String(shownLines.has(one.dataset.line!))));
  }
  /** Svítí jen lidé vybraných rodů; další klepnutí rod zase odebere. */
  function toggleLine(label: string): void {
    const next = new Set(shownLines);
    if (!next.delete(label)) next.add(label);
    if (picking) actions.cancel!();
    select(null);
    if (!next.size) return flyToward(whole);
    showLines(next);
    const members = all.filter((p) => p.stream.label !== null && next.has(p.stream.label));
    lit = new Set(members.map((p) => p.id));
    say(`${[...next].join(', ')}: ${plural(members.length, ['člověk', 'lidé', 'lidí'])}`);
    flyToward(() => around(lit!, reading()));
  }

  const slider = find<HTMLInputElement>('.river-time input'), told = find<HTMLOutputElement>('.river-time output');
  const play = find('[data-act="play"]');
  let playing: { since: number; from: number } | null = null;
  slider.min = String(first - 1);
  slider.max = String(today);
  slider.value = String(today);
  function setYear(next: number): void {
    year = next >= today ? null : next;
    slider.value = String(next);
    const people = (n: number) => `${n} ${n === 1 ? 'člověk' : n > 1 && n < 5 ? 'lidé' : 'lidí'}`;
    if (year === null) told.innerHTML = `<b>Dnes</b> · v řece je ${people(all.length)}, první kolem roku ${first}`;
    else {
      const alive = all.filter((p) => eraOf(p, year) === 'alive');
      told.innerHTML = `<b>${year}</b> · žije asi ${people(alive.length)}, předků z toho ${alive.filter((p) => line.has(p.id)).length}`;
    }
    slider.setAttribute('aria-valuetext', told.textContent);
    redraw();
  }
  function advance(now: number): void {
    const at = playing!.from + ((now - playing!.since) / PLAY_MS) * (today - first);
    if (at >= today) return stop(true);
    const step = calm.matches ? 10 : 1; // kdo nechce pohyb, dostane jen snímky po desetiletích
    const next = Math.round(at / step) * step;
    if (next !== year) setYear(next);
  }
  function stop(toToday = false): void {
    playing = null;
    play.textContent = '▶';
    play.setAttribute('aria-label', 'Přehrát, jak rod přibýval');
    if (toToday && year !== null) setYear(today);
  }
  function togglePlay(): void {
    if (playing) return stop();
    select(null);
    const from = year ?? first - 1;
    setYear(from);
    playing = { since: performance.now(), from };
    play.textContent = '❚❚';
    play.setAttribute('aria-label', 'Zastavit');
    flyToward(whole);
  }
  slider.addEventListener('input', () => { playing = null; stop(); setYear(Number(slider.value)); });

  // --- ovládání -----------------------------------------------------------------------------------------------------
  const actions: Record<string, () => void> = {
    home: () => { stop(true); if (own && nearest) { select(null); flyToward(() => around(line, reading())); } else select(start); },
    all: () => { select(null); flyToward(whole); },
    in: () => flyTo(zoomCamera(camera, 1.6, view.width / 2, view.height / 2, [least * 0.9, MOST], stretch)),
    out: () => flyTo(moveCamera(zoomCamera(camera, 1 / 1.6, view.width / 2, view.height / 2, [least * 0.9, MOST], stretch), 0, 0, bounds, view)),
    close: () => { select(null); stage.focus({ preventScroll: true }); },
    play: togglePlay,
    'print-all': () => void print('all'),
    'print-line': () => void print('line'),
    pick: () => {
      picking = selected;
      card.hidden = true;
      find('.river-pick').hidden = false;
      find('.river-pick span').textContent = `S kým souvisí ${people.get(selected!)!.name}? Druhého člověka najdi nahoře, nebo na něj klepni v řece.`;
      input.focus();
    },
    cancel: () => { const id = picking; picking = null; find('.river-pick').hidden = true; select(id, false); },
    big: () => {
      const big = root.classList.toggle('big');
      document.documentElement.classList.toggle('river-open', big);
      find('[data-act="big"]').setAttribute('aria-pressed', String(big));
    },
  };
  root.addEventListener('click', (event) => {
    const target = event.target as HTMLElement;
    const act = target.closest<HTMLElement>('[data-act]')?.dataset.act;
    if (act) return actions[act]?.();
    const family = target.closest<HTMLElement>('[data-line]')?.dataset.line;
    if (family !== undefined) return toggleLine(family);
    const from = target.closest<HTMLElement>('[data-way]')?.dataset.way;
    if (from) return showWay(from, selected!);
    if (target.closest('[data-swap]') && way) return showWay(way.to, way.from);
    const id = target.closest<HTMLElement>('.river-card [data-id]')?.dataset.id;
    if (!id) return;
    select(id);
    card.focus({ preventScroll: true });
  });

  stage.addEventListener('wheel', (event) => {
    event.preventDefault();
    const unit = event.deltaMode === 1 ? 33 : event.deltaMode === 2 ? 300 : 1; // řádky / stránky → px
    const delta = Math.max(-120, Math.min(120, event.deltaY * unit));
    zoom(Math.exp(-delta * (event.ctrlKey ? 0.012 : 0.0025)), event.offsetX, event.offsetY);
  }, { passive: false });

  const pointers = new Map<number, { x: number; y: number }>();
  const local = (event: PointerEvent) => {
    const box = canvas.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  };
  const reach = (event: PointerEvent) => Math.max(event.pointerType === 'mouse' ? 10 : 22, RADIUS * camera.k * 1.4);
  const under = (event: PointerEvent) => {
    const { x, y } = local(event);
    return nearestPoint(year === null ? all : all.filter((p) => eraOf(p, year) !== 'before'), x, y, reach(event));
  };
  let moved = 0, pinch = 0, tapped = 0;
  stage.addEventListener('pointerdown', (event) => {
    if (!pointers.size) moved = 0;
    pointers.set(event.pointerId, local(event));
    stage.setPointerCapture(event.pointerId);
    pinch = 0;
    moving = null;
  });
  stage.addEventListener('pointermove', (event) => {
    const before = pointers.get(event.pointerId);
    if (!before) {
      const id = under(event)?.id ?? null;
      stage.classList.toggle('pointing', id !== null);
      if (id !== hovered) { hovered = id; redraw(); }
      return;
    }
    const now = local(event);
    pointers.set(event.pointerId, now);
    if (pointers.size > 1) {
      const [a, b] = [...pointers.values()] as [typeof now, typeof now];
      const distance = Math.hypot(a.x - b.x, a.y - b.y);
      moved += 10;
      if (pinch) zoom(distance / pinch, (a.x + b.x) / 2, (a.y + b.y) / 2);
      pinch = distance;
    } else moved += Math.hypot(now.x - before.x, now.y - before.y);
    if (moved < 6) return;
    stage.classList.add('dragging');
    camera = moveCamera(camera, (now.x - before.x) / pointers.size, (now.y - before.y) / pointers.size, bounds, view);
    redraw();
  });
  const release = (event: PointerEvent) => {
    if (!pointers.delete(event.pointerId)) return;
    pinch = 0;
    if (pointers.size) return;
    stage.classList.remove('dragging');
    if (event.type !== 'pointerup' || moved >= 6) return;
    const hit = under(event), { x, y } = local(event);
    const twice = event.timeStamp - tapped < 320;
    tapped = event.timeStamp;
    if (hit) select(hit.id);
    else if (twice) flyTo(zoomCamera(camera, 2, x, y, [least * 0.9, MOST], stretch));
    else if (selected || way || shownLines.size) select(null);
  };
  stage.addEventListener('pointerup', release);
  stage.addEventListener('pointercancel', release);
  stage.addEventListener('pointerleave', () => { if (hovered) { hovered = null; redraw(); } });

  const ARROWS: Record<string, Direction> = { ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right' };
  stage.addEventListener('keydown', (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const act = ({ '+': 'in', '=': 'in', '-': 'out', '0': 'all', Escape: 'close' } as Record<string, string>)[event.key];
    const arrow = ARROWS[event.key];
    const leave = act === 'close' && !selected && !way && !shownLines.size && root.classList.contains('big');
    if (act) actions[act === 'close' && picking ? 'cancel' : leave ? 'big' : act]!();
    else if (arrow) {
      const next = selected ? neighbor(people, selected, arrow) : start;
      if (next) select(next); else say('Tímhle směrem už nikdo není.');
    } else if (event.key === 'Enter' && selected && named(people.get(selected)!)) location.href = href.person(selected);
    else return;
    event.preventDefault();
  });
  root.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || event.target === stage) return;
    if (!card.hidden && card.contains(event.target as Node)) actions.close!();
    else if (root.classList.contains('big')) actions.big!();
  });

  // --- začátek ------------------------------------------------------------------------------------------------------
  function resize(): void {
    const before = view;
    view = { width: stage.clientWidth, height: stage.clientHeight };
    if (before.width === view.width && before.height === view.height) return; // pozorovatel se ozve i bez změny
    ({ least, stretch } = stretchFor(bounds, room()));
    if (before.width === 1) camera = whole();
    else {
      const target = moving && aim;
      moving = null;
      camera = fitAgain(before);
      if (target) flyToward(target);
    }
    redraw();
  }
  /** Po změně velikosti zůstane uprostřed, co tam bylo. */
  function fitAgain(before: typeof view): Camera {
    const k = Math.max(camera.k, least), v = stretch(k);
    const wx = (before.width / 2 - camera.x) / camera.k, wy = (before.height / 2 - camera.y) / camera.v;
    return { k, v, x: view.width / 2 - wx * k, y: view.height / 2 - wy * v };
  }
  find('.river-loading').remove();
  new ResizeObserver(resize).observe(stage);
  resize();
  setYear(today);
  const [id, to] = [params.get('id'), params.get('cesta')];
  if (id && people.has(id)) { if (to && people.has(to)) showWay(id, to); else select(id); }
}

/** Známé rody mají barvu z webu, ostatní větší z palety; malé jsou nenápadné. */
export function streamColors(streams: RiverStream[]): string[] {
  let next = 0;
  return streams.map(({ color, size }) => color ?? (size < SMALL_STREAM ? QUIET : COLORS[next++ % COLORS.length]!));
}

function deathOf({ years, living }: TreePerson): number | null {
  if (living) return null;
  const tail = years.startsWith('†') ? years : years.split('–')[1];
  return Number(/\d{4}/.exec(tail ?? '')?.[0]) || null;
}

/** Křestní jméno a příjmení na dva řádky; „žijící osoba“ zůstane vcelku. */
function shortName({ name, living }: TreePerson): [string, string] {
  if (living && name === name.toLowerCase()) return [name, ''];
  const [given = '', ...rest] = name.split(',')[0]!.trim().split(' ');
  return [given, rest.join(' ')];
}

/** „žijící osoba“ v „přehledu“ žádné nemá. */
const initials = ({ short, name, living }: Point) =>
  (living && name === name.toLowerCase() ? '' : short.filter(Boolean).map((part) => /\p{L}/u.exec(part)?.[0] ?? '?').join(''));

function familiesOf(people: Map<string, Point>, tree: Tree): Family[] {
  const families = new Map<string, Family>();
  const family = (ids: string[]) => {
    const key = ids.join();
    const known = families.get(key);
    if (known) return known;
    const parents = ids.map((id) => people.get(id)!);
    const made: Family = {
      parents, children: [], jx: parents.reduce((sum, p) => sum + p.wx, 0) / parents.length,
      jy: Math.max(...parents.map((p) => p.wy)) + YEAR * 4,
    };
    families.set(key, made);
    return made;
  };
  for (const child of people.values()) if (child.up.length) family([...child.up].sort()).children.push({ point: child, sure: true });
  for (const { partners } of tree.couples) family([...partners].sort());
  for (const { child, parent, preferred } of tree.parents) {
    if (!preferred) families.set(`?${parent}-${child}`, {
      parents: [people.get(parent)!], children: [{ point: people.get(child)!, sure: false }], jx: 0, jy: 0,
    });
  }
  return [...families.values()];
}

/** Barva `a` smíchaná s `b`; obě `#rrggbb`. */
function mix(a: string, b: string, part: number): string {
  const [x, y] = [a, b].map((hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)));
  return `rgb(${x!.map((value, i) => Math.round(value + (y![i]! - value) * part)).join()})`;
}
