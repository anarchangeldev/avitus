// Domy, kostely a stromy podrobného čtverce. Půdorysy jsou z OpenStreetMap, výšky, střechy a stromy jsou ilustrace.
import * as THREE from 'three';

import { heightAt, seeded } from '../relief.ts';
import { type Ground, SEASONED, shared } from './ground.ts';

const REACH = 2.6; // km od středu, kde ještě rostou stromy
const TREES = matchMedia('(pointer: coarse)').matches ? 7000 : 18000;
const WALLS = ['#f3e8d3', '#efdcbd', '#e8d3b4', '#f6efe0', '#e3c9a5'];
const ROOFS = ['#a8563c', '#b8654a', '#96503b', '#8b5a45', '#7a5548'];
const FLATS = ['#b9aa98', '#a89a8b', '#c4b5a0', '#9d8f84'];
const LEAVES = ['#5b7d4e', '#66894f', '#4f7049', '#76965a', '#587b57'];

export interface Props {
  group: THREE.Group;
  grown: { value: number }; // 0 = schované v zemi
  drop(): void;
}

interface Item {
  x: number;
  y: number;
  size: [number, number, number]; // šířka, výška, hloubka v metrech
  angle: number;
  low: string; // barva spodku
  high: string; // barva vršku
}

/** Domy a stromy; `grove` = stromy na skutečných místech (x, y, výška), jinak rostou podle lesů na mapě. */
export function makeProps(ground: Ground, center: THREE.Vector2, rows = ground.full.file.houses ?? [], grove?: Float32Array | null, blocks?: Float32Array): Props {
  const { file } = ground.full;
  const chance = seeded(Math.round(file.x * 7 + file.y));
  const any = (list: string[]) => list[Math.floor(chance() * list.length)]!;
  const houses: Item[] = [];
  const churches: Item[] = [];
  const spires: Item[] = [];
  for (const [x, y, width, depth, angle, church, known] of rows as [number, number, number, number, number, number, number?][]) {
    const at = { x: file.x + x / 1000, y: file.y + y / 1000, angle: (angle * Math.PI) / 180 };
    const height = known && known > 3 ? Math.min(known, 90) : Math.min(5 + Math.min(width, depth) * 0.32 + chance() * 2, 15);
    if (!church) {
      houses.push({ ...at, size: [width * 1.3, height, depth * 1.3], low: any(WALLS), high: any(ROOFS) });
      continue;
    }
    const wide = Math.max(width, 9);
    const deep = Math.max(depth, 7);
    churches.push({ ...at, size: [wide * 1.15, Math.min(8 + deep * 0.5, 20), deep * 1.15], low: '#faf4e6', high: '#a04a34' });
    const side = (wide * 0.5) / 1000;
    const tower = Math.min(deep * 0.6, 12);
    spires.push({
      x: at.x + Math.cos(at.angle) * side, y: at.y + Math.sin(at.angle) * side, angle: at.angle,
      size: [tower, Math.min(20 + deep, 46), tower], low: '#faf4e6', high: '#5f6f66',
    });
  }
  const parts = [
    { shape: house(0.42), items: houses }, { shape: house(0.55), items: churches }, { shape: spire(), items: spires },
    ...(grove === null ? [] : grove ? planted(grove, chance, any) : trees(ground, chance, any)),
  ];
  const grown = { value: 0 };
  const group = new THREE.Group();
  const used: { dispose(): void }[] = [];
  const solid = material(grown, ground.blend, false);
  const shadow = material(grown, ground.blend, true);
  used.push(solid, shadow);
  const made: THREE.BufferGeometry[] = [];
  for (const { shape, items } of parts) {
    used.push(shape);
    if (items.length) made.push(instances(shape, items, ground, center, chance));
  }
  if (blocks?.length) made.push(prisms(blocks, ground, center, chance));
  for (const geometry of made) {
    used.push(geometry);
    for (const [look, order] of [[shadow, 1], [solid, 2]] as const) {
      const mesh = new THREE.Mesh(geometry, look);
      mesh.frustumCulled = false;
      mesh.renderOrder = order;
      group.add(mesh);
    }
  }
  return { group, grown, drop: () => used.forEach((thing) => thing.dispose()) };
}

function planted(grove: Float32Array, chance: () => number, any: (list: string[]) => string): { shape: THREE.BufferGeometry; items: Item[] }[] {
  const [dark, round]: [Item[], Item[]] = [[], []];
  for (let i = 0; i < grove.length; i += 3) {
    const pointed = chance() < 0.5;
    const tall = Math.min(Math.max(grove[i + 2]! * (0.75 + chance() * 0.35), 4), 32);
    const wide = pointed ? tall * 0.5 : tall * 0.72;
    (pointed ? dark : round).push({ x: grove[i]!, y: grove[i + 1]!, size: [wide, tall, wide], angle: chance() * 6, low: '#7a5f45', high: any(LEAVES) });
  }
  return [{ shape: fir(), items: dark }, { shape: leafy(), items: round }];
}

function trees(ground: Ground, chance: () => number, any: (list: string[]) => string): { shape: THREE.BufferGeometry; items: Item[] }[] {
  const { file, points, cover } = ground.full;
  const cell = file.size / file.cells;
  const middle = file.cells / 2;
  const spots: number[] = [];
  const reach = Math.floor(REACH / cell);
  for (let row = middle - reach; row <= middle + reach; row++) for (let col = middle - reach; col <= middle + reach; col++) {
    if (cover[row * points + col] === 1 && Math.hypot(row - middle, col - middle) <= reach) spots.push(row * points + col);
  }
  const share = Math.min(TREES / Math.max(spots.length, 1), 2.2);
  const [dark, round]: [Item[], Item[]] = [[], []];
  for (const spot of spots) for (let left = share; left > 0; left--) {
    if (chance() > left) continue;
    const x = file.x + ((spot % points) + chance() - 0.5) * cell;
    const y = file.y + file.size - (Math.floor(spot / points) + chance() - 0.5) * cell;
    const pointed = chance() < 0.55;
    const tall = 13 + chance() * 9;
    const wide = pointed ? tall * 0.55 : tall * 0.75;
    (pointed ? dark : round).push({ x, y, size: [wide, tall, wide], angle: chance() * 6, low: '#7a5f45', high: any(LEAVES) });
  }
  return [{ shape: fir(), items: dark }, { shape: leafy(), items: round }];
}

/** Domy se skutečným půdorysem (tvar dat je v live/worker.ts). */
function prisms(blocks: Float32Array, ground: Ground, center: THREE.Vector2, chance: () => number): THREE.BufferGeometry {
  let count = 0;
  for (let i = 0; i < blocks.length; i += 5 + blocks[i + 4]! * 5) count += blocks[i + 4]!;
  const [position, normal, part] = [new Float32Array(count * 3), new Float32Array(count * 3), new Float32Array(count)];
  const [place, size, low, high] = [new Float32Array(count * 4), new Float32Array(count * 4), new Float32Array(count * 3), new Float32Array(count * 4)];
  const paint = (list: string[]) => new THREE.Color().setStyle(list[Math.floor(chance() * list.length)]!, THREE.LinearSRGBColorSpace);
  let to = 0;
  for (let i = 0; i < blocks.length;) {
    const [x, y, tall, area, points] = [blocks[i]!, blocks[i + 1]!, blocks[i + 2]!, blocks[i + 3]!, blocks[i + 4]!];
    const wall = paint(WALLS);
    const roof = paint(area > 5000 || tall > 26 || chance() < 0.2 ? FLATS : ROOFS); // jaká střecha tam je, mapa neví
    const when = chance();
    const at = heightAt(ground.relief, x, y) / 1000;
    const above = ground.parent ? heightAt(ground.parent.relief, x, y) / 1000 : 0;
    i += 5;
    for (let k = 0; k < points; k++, i += 5, to++) {
      const up = blocks[i + 2]!;
      const [nx, ny] = [blocks[i + 3]!, blocks[i + 4]!];
      position.set([blocks[i]!, up, -blocks[i + 1]!], to * 3);
      normal.set([nx, nx || ny ? 0 : 1, -ny], to * 3);
      part[to] = nx || ny ? 0 : 1;
      place.set([x - center.x, center.y - y, at, above], to * 4);
      size.set([0.001, tall / 1000, 0.001, 0], to * 4);
      low.set([wall.r, wall.g, wall.b], to * 3);
      high.set([roof.r, roof.g, roof.b, when], to * 4);
    }
  }
  const geometry = new THREE.BufferGeometry();
  const add = (name: string, array: Float32Array, each: number) => geometry.setAttribute(name, new THREE.BufferAttribute(array, each));
  add('position', position, 3);
  add('normal', normal, 3);
  add('part', part, 1);
  add('place', place, 4);
  add('size', size, 4);
  add('low', low, 3);
  add('high', high, 4);
  return geometry;
}

function instances(shape: THREE.BufferGeometry, items: Item[], ground: Ground, center: THREE.Vector2, chance: () => number): THREE.InstancedBufferGeometry {
  const geometry = new THREE.InstancedBufferGeometry();
  for (const name of ['position', 'normal', 'part']) geometry.setAttribute(name, shape.getAttribute(name));
  geometry.instanceCount = items.length;
  const place = new Float32Array(items.length * 4);
  const size = new Float32Array(items.length * 4);
  const [low, high] = [new Float32Array(items.length * 3), new Float32Array(items.length * 4)];
  const color = new THREE.Color();
  items.forEach((item, i) => {
    const above = ground.parent ? heightAt(ground.parent.relief, item.x, item.y) / 1000 : 0;
    place.set([item.x - center.x, center.y - item.y, heightAt(ground.relief, item.x, item.y) / 1000, above], i * 4);
    size.set([...item.size.map((metres) => metres / 1000), item.angle], i * 4);
    low.set(color.setStyle(item.low, THREE.LinearSRGBColorSpace).toArray(), i * 3);
    high.set([...color.setStyle(item.high, THREE.LinearSRGBColorSpace).toArray(), chance()], i * 4);
  });
  const add = (name: string, array: Float32Array, each: number) => geometry.setAttribute(name, new THREE.InstancedBufferAttribute(array, each));
  add('place', place, 4);
  add('size', size, 4);
  add('low', low, 3);
  add('high', high, 4);
  return geometry;
}

// ------------------------------------------------------------ tvary: jednotkové, na zemi, `part` 0 = spodek, 1 = vršek, 2 = jehličí, 3 = listí

function solid(faces: [part: number, ...corners: [number, number, number][]][]): THREE.BufferGeometry {
  const [position, part]: [number[], number[]] = [[], []];
  for (const [kind, ...corners] of faces) for (let i = 1; i + 1 < corners.length; i++) {
    position.push(...corners[0]!, ...corners[i]!, ...corners[i + 1]!);
    part.push(kind, kind, kind);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(position, 3));
  geometry.setAttribute('part', new THREE.Float32BufferAttribute(part, 1));
  geometry.computeVertexNormals();
  return geometry;
}

function house(roof: number): THREE.BufferGeometry {
  const [a, w, r] = [0.5, 1 - roof, 0.5];
  return solid([
    [0, [-a, 0, a], [a, 0, a], [a, w, a], [-a, w, a]], [0, [a, 0, -a], [-a, 0, -a], [-a, w, -a], [a, w, -a]],
    [0, [a, 0, a], [a, 0, -a], [a, w, -a], [r, 1, 0], [a, w, a]], [0, [-a, 0, -a], [-a, 0, a], [-a, w, a], [-r, 1, 0], [-a, w, -a]],
    [1, [-0.54, w - 0.04, 0.58], [0.54, w - 0.04, 0.58], [0.54, 1.03, 0], [-0.54, 1.03, 0]],
    [1, [0.54, w - 0.04, -0.58], [-0.54, w - 0.04, -0.58], [-0.54, 1.03, 0], [0.54, 1.03, 0]],
  ]);
}

function spire(): THREE.BufferGeometry {
  const ring: [number, number][] = [[-0.5, 0.5], [0.5, 0.5], [0.5, -0.5], [-0.5, -0.5]];
  return solid(ring.flatMap(([x, z], i) => {
    const [u, v] = ring[(i + 1) % 4]!;
    return [
      [0, [x, 0, z], [u, 0, v], [u, 0.6, v], [x, 0.6, z]],
      [1, [x * 1.15, 0.6, z * 1.15], [u * 1.15, 0.6, v * 1.15], [0, 1, 0]],
    ] as [number, ...[number, number, number][]][];
  }));
}

function turnedShape(rings: [part: number, radius: number, height: number][], sides: number): THREE.BufferGeometry {
  const point = (radius: number, height: number, i: number): [number, number, number] =>
    [Math.sin((i / sides) * 2 * Math.PI) * radius, height, Math.cos((i / sides) * 2 * Math.PI) * radius];
  return solid(rings.slice(1).flatMap(([part, radius, height], k) => {
    const [, below, from] = rings[k]!;
    return Array.from({ length: sides }, (_, i) =>
      [part, point(below, from, i), point(below, from, i + 1), point(radius, height, i + 1), point(radius, height, i)] as [number, ...[number, number, number][]]);
  }));
}

const fir = () => turnedShape([[0, 0.09, 0], [0, 0.09, 0.14], [2, 0.5, 0.15], [2, 0.22, 0.55], [2, 0.36, 0.55], [2, 0, 1]], 6);
const leafy = () => turnedShape([[0, 0.07, 0], [0, 0.07, 0.25], [3, 0.4, 0.3], [3, 0.5, 0.58], [3, 0.33, 0.88], [3, 0, 1]], 6);

function material(grown: { value: number }, blend: { value: number }, shadow: boolean): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    uniforms: { ...shared, grown, blend, shadow: { value: shadow ? 1 : 0 } },
    vertexShader: VERTEX, fragmentShader: FRAGMENT, side: THREE.DoubleSide, transparent: true, depthWrite: !shadow,
    // stíny, které se kryjí, nesmějí zčernat: každé místo ztmavne jednou
    stencilWrite: shadow, stencilFunc: THREE.EqualStencilFunc, stencilRef: 0, stencilZPass: THREE.IncrementStencilOp,
    polygonOffset: shadow, polygonOffsetFactor: -2, polygonOffsetUnits: -4,
  });
}

const VERTEX = /* glsl */ `
  attribute float part;
  attribute vec4 place, size, high;
  attribute vec3 low;
  uniform float exaggeration, grown, blend, shadow;
  uniform vec3 sun;
  varying vec3 vColor;
  varying float vFar;
  ${SEASONED}
  void main() {
    float turn = size.w, up = clamp(grown * 1.7 - high.w * 0.7, 0.0, 1.0);
    up = up * up * (3.0 - 2.0 * up);
    mat2 spin = mat2(cos(turn), -sin(turn), sin(turn), cos(turn));
    vec2 flat_ = spin * (position.xz * size.xz) * up;
    float tall = position.y * size.y * 1.35 * up;
    float ground = mix(place.w, place.z, blend) * exaggeration;
    vec3 at = vec3(place.x + flat_.x, ground + tall, place.y + flat_.y);
    if (shadow > 0.5) at = vec3(at.x - sun.x / sun.y * tall, ground + 0.0008, at.z - sun.z / sun.y * tall);
    vec3 face = normalize(normal / max(size.xyz, vec3(1e-6)));
    face.xz = spin * face.xz;
    vec3 color = mix(low, high.rgb, min(part, 1.0));
    if (part > 2.5) color = mix(color, vec3(0.55, 0.47, 0.4), season.z * 0.8); // holé větve
    float snow = min(part, 1.0) * (0.25 + 0.6 * max(face.y, 0.0));
    color = part > 1.5 && part < 2.5 ? mix(color, vec3(0.94, 0.96, 0.99), season.z * snow) : seasoned(color, snow); // jehličí nemění barvu
    vColor = color * mix(vec3(0.6, 0.62, 0.72), vec3(1.1, 1.06, 0.98), clamp(dot(face, sun) * 0.7 + 0.4, 0.0, 1.0));
    vec4 seen = modelViewMatrix * vec4(at, 1.0);
    vFar = length(seen.xyz);
    gl_Position = projectionMatrix * seen;
  }`;

const FRAGMENT = /* glsl */ `
  uniform vec3 fog;
  uniform float fogFrom, fogTo, shadow;
  varying vec3 vColor;
  varying float vFar;
  void main() {
    float away = smoothstep(fogFrom, fogTo, vFar);
    gl_FragColor = shadow > 0.5 ? vec4(0.16, 0.14, 0.2, 0.3 * (1.0 - away)) : vec4(mix(vColor, fog, away), 1.0 - away * away);
  }`;
