// Scéna krajiny: pohled, lety, podrobnosti podle vzdálenosti a čáry přesunů. O rodině neví nic, jen souřadnice.
import * as THREE from 'three';
import { Line2 } from 'three/addons/lines/Line2.js';
import { LineGeometry } from 'three/addons/lines/LineGeometry.js';
import { LineMaterial } from 'three/addons/lines/LineMaterial.js';

import { type Flight, flight, lowest, NEAR, settle, tiltFor, type View } from '../flight.ts';
import type { Box } from '../areas.ts';
import { GRID, gridAround, gridSquare, type GridSquare, readRelief, type Relief, type ReliefFile, wanted } from '../relief.ts';
import type { Season } from '../story.ts';
import { baseUrl, type Square, squares } from './files.ts';
import { dropGround, drawnHeight, type Ground, makeGround, shared } from './ground.ts';
import { able, setTowns, squareAt } from './live/client.ts';
import { batches, DROPPED } from './live/shapes.ts';
import { makeProps, type Props } from './props.ts';

const FOV = 34;
type Level = 'mid' | 'near';
const LEVELS = ['mid', 'near'] as const;
const FROM: Record<Level, number> = { mid: 170, near: 17 }; // km: blíž se ukáže podrobnější krajina
const MOST: Record<Level, number> = matchMedia('(pointer: coarse)').matches ? { mid: 4, near: 4 } : { mid: 6, near: 9 }; // čtverců naráz
const PAUSE = 120; // ms: přes co se jen přejíždí, to se neskládá
const AGAIN = 20_000; // po nezdaru chvíli jen s tím, co je

interface Tile {
  square: Square;
  ground: Ground | null;
  props: Props[]; // po dílech, jak přicházejí
  loading: Promise<void> | null;
  used: number;
  building: number; // kolik dílů se ještě staví
  since: number; // odkdy ho pohled chce
  seen: boolean; // už jednou celý stál
  stop: AbortController | null;
  live: boolean; // složí se až na požádání z veřejných map
}

export interface Arc {
  key: string;
  from: [number, number];
  to: [number, number];
  color: string;
}

export interface Spot {
  x: number; // px od levého horního rohu
  y: number;
  seen: boolean;
}

export class Landscape {
  /** Voláno po každém nakresleném obrázku. */
  onDraw: () => void = () => {};
  view: View;

  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 5000);
  private readonly center: THREE.Vector2;
  private readonly tiles: Record<Level, Tile[]>;
  private readonly shown: Record<Level, Set<Tile>> = { mid: new Set(), near: new Set() };
  private readonly arcs = new Map<string, { group: THREE.Group; lines: Line2[]; full: number; at: number; goal: number }>();
  private flying: { path: Flight; start: number; done: () => void } | null = null;
  private nudge = 0;
  private restUntil = 0;
  private drifting = false;
  private asked = 0;
  private last = 0;
  private width = 1;
  private height = 1;
  private inset = 0;
  private aside = 0;

  private constructor(private readonly canvas: HTMLCanvasElement, private readonly base: Ground, private readonly still: boolean, private readonly live: boolean) {
    const { file } = base.full;
    this.center = new THREE.Vector2(file.x + file.size / 2, file.y + file.size / 2);
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, stencil: true, powerPreference: 'high-performance' });
    this.renderer.outputColorSpace = THREE.LinearSRGBColorSpace; // barvy obrázků už jsou, jak mají být
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, matchMedia('(pointer: coarse)').matches ? 1.75 : 2));
    this.scene.add(base.mesh);
    const tiles = (level: 'mid' | 'near') => squares(level).map((square) => fresh(square, false));
    this.tiles = { mid: tiles('mid'), near: tiles('near') };
    this.view = { x: this.center.x, y: this.center.y, dist: 900, turn: 0, tilt: tiltFor(900) };
    new ResizeObserver(() => this.resize()).observe(canvas.parentElement!);
    this.resize();
  }

  /** `still` = bez animací. Bez WebGL nebo bez souboru krajiny vyhodí chybu. */
  static async open(canvas: HTMLCanvasElement, still: boolean): Promise<Landscape> {
    if (!document.createElement('canvas').getContext('webgl2')) throw new Error('bez WebGL 2');
    const file = await load(baseUrl);
    const center = new THREE.Vector2(file.file.x + file.file.size / 2, file.file.y + file.file.size / 2);
    const { x, y, size } = file.file;
    setTowns({ x, y, size, points: file.points, cover: file.cover });
    return new Landscape(canvas, makeGround(file, 'base', null, center), still, able());
  }

  // ------------------------------------------------------------ pohled

  /** `null` = krajina, jak je: měsíc neznáme. */
  setSeason(season: Season | null): void {
    this.season.set(Number(season === 'spring'), Number(season === 'autumn'), Number(season === 'winter'));
    if (this.still) shared.season.value.copy(this.season);
    this.draw();
  }

  /** Kolik px dole a vlevo zakrývá karta; střed pohledu se posune vedle ní. */
  setInset(bottom: number, left: number): void {
    if (Math.abs(bottom - this.inset) < 2 && Math.abs(left - this.aside) < 2) return;
    [this.inset, this.aside] = [bottom, left];
    this.resize();
  }

  look(view: Partial<View>): void {
    this.stop();
    this.view = this.settled({ ...this.view, ...view });
    this.draw();
  }

  /** Přelet; hotovo i tehdy, když ho něco přeruší. */
  async fly(to: View): Promise<void> {
    this.stop();
    const goal = this.settled(to);
    this.goal = goal;
    const ready = Promise.all(LEVELS.map((level) => this.ready(level, goal)));
    if (this.still) {
      await ready;
      this.look(goal);
      return;
    }
    // Chvilku počkat na cíl, ať se po příletu nic nestaví; pomalá síť let nezdrží.
    const order = ++this.order;
    await Promise.race([ready, new Promise((done) => setTimeout(done, 700))]);
    if (order !== this.order) return;
    this.goal = null;
    const path = flight(this.view, goal);
    await new Promise<void>((done) => {
      this.flying = { path, start: performance.now(), done };
      this.draw();
    });
  }

  private order = 0;
  private readonly season = new THREE.Vector3();
  private goal: View | null = null; // kam se poletí

  stop(): void {
    this.order++;
    this.goal = null;
    this.drifting = false;
    const flying = this.flying;
    this.flying = null;
    flying?.done();
  }

  /** Pomalé kroužení kolem místa, dokud se něco nestane. */
  drift(on: boolean): void {
    this.drifting = on && !this.still;
    if (this.drifting) this.draw();
  }

  /** Pohled, ve kterém jsou všechny body. */
  around(points: [number, number][]): View {
    const [xs, ys] = [points.map((p) => p[0]), points.map((p) => p[1])];
    const [west, east, south, north] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const free = Math.max(this.height - this.inset, 100);
    const high = 2 * Math.tan((FOV / 2) * (Math.PI / 180)) * (free / this.height);
    const wide = 2 * Math.tan((FOV / 2) * (Math.PI / 180)) * (Math.max(this.width - this.aside, 100) / this.height);
    const dist = Math.max((east - west) / wide / 0.72, (north - south) / high / 0.74, 12);
    return this.settled({ x: (west + east) / 2, y: (south + north) / 2, dist, turn: 0, tilt: tiltFor(dist) });
  }

  /** Jestli místo na krajině vůbec je; dál (třeba Amerika) země není. */
  covers(x: number, y: number): boolean {
    const { file } = this.base.full;
    return x > file.x && x < file.x + file.size && y > file.y && y < file.y + file.size;
  }

  edge(): Box {
    const { x, y, size } = this.base.full.file;
    return { left: x, top: y, right: x + size, bottom: y + size };
  }

  /** Kterým směrem na obrazovce místo leží od středu pohledu. */
  way(x: number, y: number): [number, number] {
    const [dx, dy, { turn }] = [x - this.view.x, y - this.view.y, this.view];
    return [dx * Math.cos(turn) - dy * Math.sin(turn), -(dx * Math.sin(turn) + dy * Math.cos(turn))];
  }

  private settled(view: View): View {
    const areas = (level: 'mid' | 'near') => this.tiles[level].filter((tile) => !tile.live || tile.ground).map((tile) => tile.square);
    const inside = settle(view, this.base.full.file);
    if (this.lively()) return inside;
    return { ...inside, dist: Math.max(inside.dist, lowest(areas('near'), areas('mid'), inside.x, inside.y)) };
  }

  /** Odkud se na místo podívat: bez podrobné krajiny jen z výšky. */
  distanceTo(x: number, y: number): number {
    const has = (level: Level) => this.lively() || wanted(this.tiles[level].filter((tile) => !tile.live).map(({ square }) => square), x, y) >= 0;
    return has('near') ? 1.85 : has('mid') ? 12 : 90;
  }

  /** O kolik px se má krajina posunout (tažení prstem). */
  pan(dx: number, dy: number): void {
    const scale = (2 * this.view.dist * Math.tan((FOV / 2) * (Math.PI / 180))) / this.height;
    const { turn, tilt } = this.view;
    const [right, ahead] = [-dx * scale, (dy * scale) / Math.max(Math.cos(tilt), 0.35)];
    this.look({
      x: this.view.x + right * Math.cos(turn) + ahead * Math.sin(turn),
      y: this.view.y - right * Math.sin(turn) + ahead * Math.cos(turn),
    });
  }

  /** Přiblížení; bod pod prstem zůstane přibližně na místě. */
  zoom(factor: number, at?: { x: number; y: number }): void {
    const before = this.view.dist;
    const extra = this.view.tilt - tiltFor(before);
    const dist = this.settled({ ...this.view, dist: before * factor }).dist;
    const point = at && this.under(at.x, at.y);
    const share = 1 - dist / before;
    this.look({
      dist, tilt: tiltFor(dist) + extra,
      ...(point ? { x: this.view.x + (point[0] - this.view.x) * share, y: this.view.y + (point[1] - this.view.y) * share } : {}),
    });
  }

  spin(turn: number, tilt: number): void {
    this.look({ turn: this.view.turn + turn, tilt: this.view.tilt + tilt });
  }

  private under(px: number, py: number): [number, number] | null {
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2((px / this.width) * 2 - 1, 1 - (py / this.height) * 2), this.camera);
    const ground = -this.heightAt(this.view.x, this.view.y);
    const hit = ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 1, 0), ground), new THREE.Vector3());
    if (!hit || hit.distanceTo(this.camera.position) > this.view.dist * 5) return null;
    return [hit.x + this.center.x, this.center.y - hit.z];
  }

  /** Kde na obrazovce leží bod krajiny. */
  spot(x: number, y: number): Spot {
    const at = new THREE.Vector3(x - this.center.x, this.heightAt(x, y), this.center.y - y);
    const far = at.distanceTo(this.camera.position);
    at.project(this.camera);
    const [px, py] = [((at.x + 1) / 2) * this.width, ((1 - at.y) / 2) * this.height];
    const seen = at.z < 1 && far < shared.fogTo.value * 0.8 && px > -40 && px < this.width + 40 && py > 0 && py < this.height;
    return { x: px, y: py, seen };
  }

  private heightAt(x: number, y: number): number {
    const holds = ({ square, ground }: Tile) => ground!.mesh.visible
      && x > square.x && x < square.x + square.size && y > square.y && y < square.y + square.size;
    const tile = [...this.shown.near].find(holds) ?? [...this.shown.mid].find(holds);
    return drawnHeight(tile?.ground ?? this.base, x, y) * shared.exaggeration.value;
  }

  // ------------------------------------------------------------ podrobnosti

  /** Jde teď složit krajinu kdekoliv? */
  lively(): boolean {
    return this.live && performance.now() > this.restUntil;
  }

  /** Dokresluje se ještě místo pod pohledem? */
  get busy(): boolean {
    return this.lively() && LEVELS.some((level) => {
      const [main] = this.due(level, this.view);
      return main !== undefined && !main.ground;
    });
  }

  /** Je vidět všechno, co na tomhle místě být má? */
  get complete(): boolean {
    if (this.flying || this.goal) return false;
    const near = this.due('near', this.view);
    return near.length > 0 && near.every((tile) => this.shown.near.has(tile) && !tile.building && tile.ground!.blend.value === 1
      && tile.props.every(({ grown }) => grown.value === 1));
  }

  /** Čtverce, které mají být kolem pohledu vidět; ten pod pohledem je první. */
  private due(level: Level, view: View): Tile[] {
    const { x, y, dist, turn } = view;
    if (dist > FROM[level]) return [];
    if (!this.lively()) { // jen to, co je připravené, a ne přes to, co už stojí
      const prepared = this.tiles[level].filter((tile) => !tile.live);
      const tile = prepared[wanted(prepared.map(({ square }) => square), x, y)];
      return tile && ![...this.shown[level]].some((other) => other.live && overlap(other.square, tile.square)) ? [tile] : [];
    }
    const { size } = GRID[level];
    const ahead = Math.min(dist * 0.5, size * 0.6);
    const reach = Math.min(Math.max(dist * 0.9, size * 0.45), size * 2);
    return gridAround(level, [x, y], [x + Math.sin(turn) * ahead, y + Math.cos(turn) * ahead], reach, MOST[level]).map((square) => this.cell(level, square));
  }

  private cell(level: Level, square: GridSquare): Tile {
    const known = this.tiles[level].find((tile) => tile.square.url === square.url);
    if (known) return known;
    const made = fresh(square, true);
    this.tiles[level].push(made);
    return made;
  }

  /** Cíl letu: vyžádá si celé okolí, čeká se jen na čtverec pod ním. */
  private ready(level: Level, view: View): Promise<void> {
    const [main] = this.due(level, view).map((tile) => this.get(level, tile));
    return main ?? Promise.resolve();
  }

  private get(level: Level, tile: Tile): Promise<void> {
    tile.used = performance.now();
    return tile.loading ??= (async () => {
      const stop = new AbortController();
      tile.stop = stop;
      try {
        const { x, y, size } = tile.square; // podle názvu souboru, tedy jen přibližně
        const at = this.goal ?? this.view;
        const coming = tile.live ? squareAt(tile.square.url, [at.x, at.y], stop.signal) : load(tile.square.url);
        coming.catch(() => {}); // chybu ohlásí až await níž
        let parent = this.base;
        if (level === 'near') {
          const above = this.above(tile, x + size / 2, y + size / 2);
          if (above) await this.get('mid', above);
          if (tile.live && !above?.ground) throw new Error(DROPPED);
          parent = above?.ground ?? this.base;
        }
        const came = await coming;
        const land = 'land' in came ? { ...came.land, points: came.land.file.cells + 1 } : came;
        const ground = makeGround(land, level, parent, this.center, 'land' in came ? came.image : undefined);
        Object.assign(tile.square, { x: land.file.x, y: land.file.y });
        ground.mesh.visible = false;
        this.scene.add(ground.mesh);
        if (level === 'near') {
          await breath();
          this.plant(tile, 'land' in came ? makeProps(ground, this.center, came.houses, came.trees) : makeProps(ground, this.center));
        }
        tile.ground = ground;
        if ('land' in came) void this.build(tile, came.blocks);
        this.forget();
        this.draw();
      } catch (error) {
        if (error instanceof Error && error.message === DROPPED) {
          tile.loading = null;
          this.draw();
          return;
        }
        console.warn('krajina: podrobnosti se nenačetly', error); // hrubší krajina zatím stačí, za chvíli znovu
        setTimeout(() => { tile.loading = null; this.draw(); }, AGAIN);
        if (tile.live && this.due(level, this.goal ?? this.view)[0] === tile) { // okraj chybět může, místo pod pohledem ne
          this.restUntil = performance.now() + AGAIN;
          const higher = this.settled(this.view); // zblízka by tu zůstala jen rozmazaná země
          if (!this.flying && higher.dist > this.view.dist) void this.fly({ ...higher, tilt: tiltFor(higher.dist) });
        }
      }
    })();
  }

  /** Hrubší čtverec, ve kterém podrobný leží. */
  private above(tile: Tile, x: number, y: number): Tile | null {
    if (tile.live) return this.cell('mid', gridSquare('mid', x, y));
    const prepared = this.tiles.mid.filter((other) => !other.live);
    return prepared[wanted(prepared.map(({ square }) => square), x, y)] ?? null;
  }

  private plant(tile: Tile, props: Props): void {
    props.group.visible = false;
    tile.props.push(props);
    this.scene.add(props.group);
  }

  /** Větší domy po dávkách, aby se obraz nezasekl. */
  private async build(tile: Tile, blocks: Float32Array): Promise<void> {
    const { ground } = tile;
    tile.building++;
    for (const part of batches(blocks)) {
      await breath();
      if (!ground || tile.ground !== ground) break; // čtverec mezitím zmizel
      this.plant(tile, makeProps(ground, this.center, [], null, part));
      this.draw();
    }
    tile.building--;
    this.draw();
  }

  private forget(): void {
    const old = (level: Level) => this.tiles[level]
      .filter((tile) => tile.ground && !this.shown[level].has(tile) && !this.tiles.near.some((near) => near.ground?.parent === tile.ground))
      .sort((a, b) => b.used - a.used).slice(MOST[level]);
    const drop = (tile: Tile) => {
      this.scene.remove(tile.ground!.mesh);
      dropGround(tile.ground!);
      for (const props of tile.props) {
        this.scene.remove(props.group);
        props.drop();
      }
      Object.assign(tile, { ground: null, props: [], loading: null, seen: false });
    };
    old('near').forEach(drop);
    old('mid').forEach(drop);
  }

  /** Vyžádá si čtverce, u kterých pohled chvíli zůstal, a odvolá ty, od kterých odešel; let si o cíl řekne sám. */
  private request(level: Level, due: Tile[]): void {
    if (this.flying || this.goal) return;
    const gone = Math.max(GRID[level].size * 2, this.view.dist * 1.5); // soused, kterého pohled mine jen otočením, se dodělá
    const now = performance.now();
    for (const tile of this.tiles[level]) if (tile.live && !tile.ground && !due.includes(tile)) {
      tile.since = 0;
      if (tile.loading && this.far(tile) > gone && !(level === 'mid' && this.tiles.near.some((near) => near.loading && !near.ground && overlap(near.square, tile.square)))) tile.stop?.abort();
    }
    for (const tile of due) {
      tile.used = now;
      if (tile.loading) continue;
      tile.since ||= now;
      if (!tile.live || now - tile.since >= PAUSE) void this.get(level, tile);
      else this.nudge ||= window.setTimeout(() => { this.nudge = 0; this.draw(); }, PAUSE);
    }
  }

  /** Jak daleko od pohledu má čtverec střed. */
  private far({ square }: Tile): number {
    return Math.hypot(square.x + square.size / 2 - this.view.x, square.y + square.size / 2 - this.view.y);
  }

  /** Které čtverce jsou vidět a jak moc; vrací, jestli se ještě něco prolíná. */
  private detail(level: Level, step: number): boolean {
    const due = this.due(level, this.view);
    this.request(level, due);
    const shown = this.shown[level];
    for (const tile of due) if (tile.ground && (tile.ground.parent === this.base || [...this.shown.mid].some(({ ground }) => ground === tile.ground!.parent))) shown.add(tile);
    // Co stojí, zůstává: zmizí to až z velké výšky, nebo když už je čtverců moc.
    const { dist } = this.view;
    const holds = (tile: Tile) => level === 'mid' && [...this.shown.near].some((near) => near.ground!.parent === tile.ground);
    const spare = [...shown].filter((tile) => !due.includes(tile) && !holds(tile)).sort((a, b) => this.far(b) - this.far(a));
    const leaving = new Set(dist > FROM[level] * 1.35 ? spare : spare.slice(0, Math.max(shown.size - MOST[level] - 3, 0)));
    let again = false;
    for (const tile of shown) {
      const { blend } = tile.ground!;
      if (leaving.has(tile)) {
        for (const { grown } of tile.props) grown.value = towards(grown.value, 0, step / 0.3);
        if (tile.props.every(({ grown }) => grown.value === 0)) blend.value = towards(blend.value, 0, step / 0.4);
        again = true;
      } else {
        blend.value = towards(blend.value, 1, step / (tile.seen ? 0.25 : 0.5));
        // domy vyrostou jen napoprvé, při návratu se hned ukážou
        for (const { grown } of tile.props) if (tile.seen || blend.value === 1) grown.value = towards(grown.value, 1, step / (tile.seen ? 0.25 : 0.8));
        const done = blend.value === 1 && tile.props.every(({ grown }) => grown.value === 1);
        tile.seen ||= done && !tile.building;
        again ||= !done;
      }
      const visible = blend.value > 0;
      tile.ground!.mesh.visible = visible;
      for (const { group, grown } of tile.props) group.visible = visible && grown.value > 0;
      if (!visible && leaving.has(tile)) shown.delete(tile);
    }
    this.join(level);
    return again;
  }

  /** Pod podrobným čtvercem se hrubší nekreslí a mezi hotovými sousedy se okraj nerozpíjí. */
  private join(level: Level): void {
    const tiles = [...this.shown[level]].filter(({ ground }) => ground!.mesh.visible);
    const beside = ({ square }: Tile, dx: number, dy: number) => tiles
      .find((tile) => tile.square.x === square.x + dx * square.size && tile.square.y === square.y + dy * square.size)?.ground!.blend.value ?? 0;
    const parents = level === 'mid' ? [this.base] : [this.base, ...this.tiles.mid.flatMap(({ ground }) => ground ?? [])];
    for (const parent of parents) {
      const inner = tiles.filter(({ ground }) => ground!.parent === parent);
      if (level === 'near' && parent === this.base && !inner.length) continue; // díry po hrubších čtvercích nechat
      parent.holes.value.forEach((hole, i) => {
        const square = inner[i]?.square;
        if (square) hole.set(square.x - this.center.x, this.center.y - square.y - square.size, square.x + square.size - this.center.x, this.center.y - square.y);
        else hole.set(0, 0, 0, 0);
      });
    }
    for (const tile of tiles) tile.ground!.sides.value.set(beside(tile, -1, 0), beside(tile, 1, 0), beside(tile, 0, -1), beside(tile, 0, 1));
  }

  // ------------------------------------------------------------ čáry přesunů

  /** Které přesuny ukázat; nové se dokreslí od začátku ke konci. */
  setArcs(arcs: Arc[]): void {
    const keys = new Set(arcs.map((arc) => arc.key));
    for (const [key, arc] of this.arcs) if (!keys.has(key)) {
      this.scene.remove(arc.group);
      arc.lines.forEach((line) => { line.geometry.dispose(); line.material.dispose(); });
      this.arcs.delete(key);
    }
    for (const arc of arcs) if (!this.arcs.has(arc.key)) this.arcs.set(arc.key, this.makeArc(arc));
    this.draw();
  }

  private makeArc({ from, to, color }: Arc) {
    const way = Math.hypot(to[0] - from[0], to[1] - from[1]);
    const points: number[] = [];
    for (let i = 0; i <= 60; i++) {
      const t = i / 60;
      const [x, y] = [from[0] + (to[0] - from[0]) * t, from[1] + (to[1] - from[1]) * t];
      points.push(x - this.center.x, Math.sin(Math.PI * t) * way * 0.22 + 0.02, this.center.y - y);
    }
    const lines = ([['#fff8ea', 6], [color, 3.4]] as const).map(([paint, linewidth], i) => {
      const line = new Line2(new LineGeometry().setPositions(points), new LineMaterial({
        color: new THREE.Color().setStyle(paint, THREE.LinearSRGBColorSpace), linewidth, depthTest: false, transparent: true,
      }));
      line.frustumCulled = false;
      line.renderOrder = 10 + i;
      return line;
    });
    const group = new THREE.Group();
    group.add(...lines);
    this.scene.add(group);
    return { group, lines, full: 60, at: this.still ? 1 : 0, goal: 1 };
  }

  // ------------------------------------------------------------ kreslení

  private resize(): void {
    const { clientWidth, clientHeight } = this.canvas.parentElement!;
    if (!clientWidth || !clientHeight) return;
    [this.width, this.height] = [clientWidth, clientHeight];
    this.renderer.setSize(clientWidth, clientHeight, false);
    this.camera.aspect = clientWidth / clientHeight;
    this.camera.setViewOffset(clientWidth, clientHeight, -this.aside / 2, this.inset / 2, clientWidth, clientHeight);
    this.camera.updateProjectionMatrix();
    this.draw();
  }

  draw(): void {
    this.asked ||= requestAnimationFrame((now) => this.frame(now));
  }

  private frame(now: number): void {
    this.asked = 0;
    const step = Math.min((now - this.last) / 1000, 0.25);
    this.last = now;
    let again = false;
    if (this.flying) {
      const { path, start, done } = this.flying;
      const t = path.seconds ? Math.min((now - start) / 1000 / path.seconds, 1) : 1;
      this.view = this.settled(path.at(Math.max(t, 0)));
      again = true;
      if (t >= 1) {
        this.flying = null;
        done();
      }
    } else if (this.drifting) {
      this.view = { ...this.view, turn: this.view.turn + step * 0.035 };
      again = true;
    }
    // převýšení: z výšky by hory nebyly vidět
    const { x, y, dist, turn, tilt } = this.view;
    const far = Math.min(Math.max(Math.log(dist / 4) / Math.log(200), 0), 1);
    shared.exaggeration.value = 1.6 + 7 * far * far;
    again = this.detail('mid', step) || again;
    again = this.detail('near', step) || again;
    const { value: colors } = shared.season;
    if (!colors.equals(this.season)) {
      for (const part of ['x', 'y', 'z'] as const) colors[part] = towards(colors[part], this.season[part], step / 1.5);
      again = true;
    }
    for (const arc of this.arcs.values()) {
      arc.at = towards(arc.at, arc.goal, step / 1.6);
      again ||= arc.at !== arc.goal;
      arc.group.scale.y = Math.max(Math.min(dist / 200, 1), 0.05);
      arc.group.visible = dist > 20; // nízko by se rozešly s terénem
      for (const line of arc.lines) line.geometry.instanceCount = Math.ceil(arc.full * arc.at);
    }
    const target = new THREE.Vector3(x - this.center.x, this.heightAt(x, y), this.center.y - y);
    const flat = Math.sin(tilt) * dist;
    this.camera.position.set(target.x - Math.sin(turn) * flat, target.y + Math.cos(tilt) * dist, target.z + Math.cos(turn) * flat);
    const [cx, cy] = [this.camera.position.x + this.center.x, this.center.y - this.camera.position.z];
    this.camera.position.y = Math.max(this.camera.position.y, this.heightAt(cx, cy) + NEAR * 0.12);
    this.camera.up.set(Math.sin(turn) * Math.cos(tilt), Math.sin(tilt), -Math.cos(turn) * Math.cos(tilt));
    this.camera.lookAt(target);
    this.camera.near = dist * 0.05;
    this.camera.far = dist * 14 + 40;
    this.camera.updateProjectionMatrix();
    shared.fogFrom.value = dist * 2.2 + 2;
    shared.fogTo.value = dist * 7 + 14;
    this.camera.updateMatrixWorld();
    this.renderer.render(this.scene, this.camera);
    this.onDraw();
    if (again) this.draw();
  }
}

const fresh = (square: Square, live: boolean): Tile => ({ square, ground: null, props: [], loading: null, used: 0, building: 0, since: 0, seen: false, stop: null, live });

const overlap = (a: Square, b: Square) => a.x < b.x + b.size && b.x < a.x + a.size && a.y < b.y + b.size && b.y < a.y + a.size;

const breath = () => new Promise<void>((done) => setTimeout(done, 12));

const towards = (value: number, goal: number, step: number) => (value < goal ? Math.min(value + step, goal) : Math.max(value - step, goal));

async function load(url: string): Promise<Relief> {
  const answer = await fetch(url);
  if (!answer.ok) throw new Error(`krajina: ${answer.status}`);
  return readRelief(await answer.json() as ReliefFile);
}
