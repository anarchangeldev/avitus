// Zem: síť výšek s obrázkem pokryvu. Podrobnější čtverec leží v hrubším, na okraji s ním splývá.
import * as THREE from 'three';

import { heightAt, type Relief } from '../relief.ts';
import { type Level, picture } from './picture.ts';

export type { Level };

/** Společné všem materiálům; mění je scéna. */
export const shared = {
  exaggeration: { value: 1 },
  fogFrom: { value: 1 },
  fogTo: { value: 2 },
  fog: { value: new THREE.Color('#efe3cb') },
  sun: { value: new THREE.Vector3(-0.58, 0.62, -0.53).normalize() },
  season: { value: new THREE.Vector3() }, // kolik je jara, podzimu a zimy; samé nuly = léto
};

/** Barva podle ročního období. Mění se jen zelené a zem pod sněhem, voda zůstává. */
export const SEASONED = /* glsl */ `
  uniform vec3 season;
  vec3 seasoned(vec3 color, float snow) {
    float green = smoothstep(0.0, 0.1, color.g - max(color.r, color.b));
    float water = smoothstep(0.02, 0.1, color.b - color.r);
    float light = dot(color, vec3(0.3, 0.59, 0.11));
    color = mix(color, vec3(0.66, 0.84, 0.42) * (0.5 + light * 0.75), season.x * green * 0.5);
    color = mix(color, vec3(0.9, 0.56, 0.26) * (0.45 + light), season.y * green * 0.7);
    return mix(color, vec3(0.94, 0.96, 0.99) * (0.78 + light * 0.28), season.z * snow * (1.0 - water));
  }`;

/** Tolik podrobnějších čtverců může ležet v jednom hrubším. */
export const HOLES = 16;

const STRIDE: Record<Level, number> = { base: 2, mid: 2, near: 1 };

export interface Ground {
  level: Level;
  relief: Relief; // v rozlišení sítě
  full: Relief;
  mesh: THREE.Mesh<THREE.BufferGeometry, THREE.ShaderMaterial>;
  parent: Ground | null;
  blend: { value: number }; // 0 = vypadá jako hrubší, 1 = podrobný
  holes: { value: THREE.Vector4[] }; // obdélníky, které kreslí podrobnější čtverce
  sides: { value: THREE.Vector4 }; // západ, východ, jih, sever: 1 = vedle leží hotový soused, okraj se nerozpíjí
}

/** `painted` = obrázek země, když už ho namaloval pomocník. */
export function makeGround(full: Relief, level: Level, parent: Ground | null, center: THREE.Vector2, painted?: ImageBitmap): Ground {
  const relief = thinned(full, STRIDE[level]);
  const blend = { value: parent ? 0 : 1 };
  const holes = { value: Array.from({ length: HOLES }, () => new THREE.Vector4()) };
  const sides = { value: new THREE.Vector4() };
  const map = texture(painted ?? picture(full, level));
  const slope = slopes(full);
  const material = new THREE.ShaderMaterial({
    uniforms: {
      ...shared, blend, holes, sides, map: { value: map }, slope: { value: slope }, isBase: { value: parent ? 0 : 1 },
      parentMap: { value: parent ? parent.mesh.material.uniforms.map!.value : map },
      parentSlope: { value: parent ? parent.mesh.material.uniforms.slope!.value : slope },
    },
    vertexShader: VERTEX, fragmentShader: FRAGMENT, transparent: true,
  });
  const mesh = new THREE.Mesh(grid(relief, STRIDE[level], parent, center), material);
  mesh.frustumCulled = false;
  return { level, relief, full, mesh, parent, blend, holes, sides };
}

function texture(image: ImageBitmap | OffscreenCanvas | HTMLCanvasElement): THREE.Texture {
  const made = new THREE.CanvasTexture(image as HTMLCanvasElement);
  made.flipY = false;
  made.colorSpace = THREE.NoColorSpace; // barvy se míchají tak, jak je vidí oko
  made.anisotropy = 8;
  made.onUpdate = () => { if (typeof ImageBitmap !== 'undefined' && image instanceof ImageBitmap) image.close(); };
  return made;
}

export function dropGround(ground: Ground): void {
  ground.mesh.geometry.dispose();
  ground.mesh.material.uniforms.map!.value.dispose();
  ground.mesh.material.uniforms.slope!.value.dispose();
  ground.mesh.material.dispose();
}

/** 0 na volném kraji čtverce, 1 kousek uvnitř. */
function inside({ relief: { file }, sides: { value: side } }: Ground, x: number, y: number): number {
  const edge = (km: number, next: number) => Math.max(km / file.size / 0.12, next);
  const t = Math.min(Math.max(Math.min(edge(x - file.x, side.x), edge(file.x + file.size - x, side.y), edge(y - file.y, side.z), edge(file.y + file.size - y, side.w)), 0), 1);
  return t * t * (3 - 2 * t);
}

/** Výška země tak, jak je právě nakreslená (km, bez převýšení). */
export function drawnHeight(ground: Ground, x: number, y: number): number {
  const own = heightAt(ground.relief, x, y) / 1000;
  if (!ground.parent) return own;
  const w = inside(ground, x, y) * ground.blend.value;
  return w === 1 ? own : own * w + drawnHeight(ground.parent, x, y) * (1 - w);
}

function thinned(full: Relief, stride: number): Relief {
  if (stride === 1) return full;
  const cells = full.file.cells / stride;
  const points = cells + 1;
  const heights = new Float32Array(points * points);
  for (let row = 0; row < points; row++) for (let col = 0; col < points; col++) {
    heights[row * points + col] = full.heights[row * stride * full.points + col * stride]!;
  }
  return { file: { ...full.file, cells }, points, heights, cover: full.cover };
}

/** Hodnoty patří do rohů buněk, obrázek má v rohu střed bodu. */
const middle = (share: number, cells: number) => (share * cells + 0.5) / (cells + 1);

function grid(relief: Relief, finer: number, parent: Ground | null, center: THREE.Vector2): THREE.BufferGeometry {
  const { file, points, heights } = relief;
  const n = points * points;
  const position = new Float32Array(n * 3);
  const uv = new Float32Array(n * 2);
  const parentUv = new Float32Array(n * 2);
  const levels = new Float32Array(n * 4); // vlastní výška, výška hrubšího, poloha ve čtverci
  for (let row = 0, i = 0; row < points; row++) for (let col = 0; col < points; col++, i++) {
    const [u, v] = [col / file.cells, row / file.cells];
    const [x, y] = [file.x + u * file.size, file.y + file.size * (1 - v)];
    position.set([x - center.x, 0, center.y - y], i * 3);
    uv.set([middle(u, file.cells * finer), middle(v, file.cells * finer)], i * 2);
    const own = heights[i]! / 1000;
    levels.set([own, parent ? heightAt(parent.relief, x, y) / 1000 : own, u, v], i * 4);
    if (parent) {
      const above = parent.relief.file;
      const cells = parent.full.file.cells;
      parentUv.set([middle((x - above.x) / above.size, cells), middle(1 - (y - above.y) / above.size, cells)], i * 2);
    }
  }
  const index = new Uint32Array(file.cells * file.cells * 6);
  for (let row = 0, i = 0; row < file.cells; row++) for (let col = 0; col < file.cells; col++, i += 6) {
    const a = row * points + col;
    index.set([a, a + points, a + 1, a + 1, a + points, a + points + 1], i);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(position, 3));
  geometry.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
  geometry.setAttribute('parentUv', new THREE.BufferAttribute(parentUv, 2));
  geometry.setAttribute('levels', new THREE.BufferAttribute(levels, 4));
  geometry.setIndex(new THREE.BufferAttribute(index, 1));
  return geometry;
}

/** Sklon na východ a na jih v každém bodě, na stínování. */
function slopes({ file, points, heights }: Relief): THREE.DataTexture {
  const data = new Uint16Array(points * points * 2);
  const cell = (file.size / file.cells) * 1000;
  const at = (row: number, col: number) => heights[row * points + col]!;
  for (let row = 0, i = 0; row < points; row++) for (let col = 0; col < points; col++, i += 2) {
    const [left, right, above, below] = [Math.max(col - 1, 0), Math.min(col + 1, points - 1), Math.max(row - 1, 0), Math.min(row + 1, points - 1)];
    data[i] = THREE.DataUtils.toHalfFloat((at(row, right) - at(row, left)) / ((right - left) * cell));
    data[i + 1] = THREE.DataUtils.toHalfFloat((at(below, col) - at(above, col)) / ((below - above) * cell));
  }
  const texture = new THREE.DataTexture(data, points, points, THREE.RGFormat, THREE.HalfFloatType);
  texture.minFilter = texture.magFilter = THREE.LinearFilter;
  texture.needsUpdate = true;
  return texture;
}

const VERTEX = /* glsl */ `
  attribute vec4 levels;
  attribute vec2 parentUv;
  uniform float exaggeration, blend, isBase;
  uniform vec4 sides;
  varying vec2 vUv, vParentUv, vPlace;
  varying float vOwn, vFar;
  void main() {
    vUv = uv; vParentUv = parentUv; vPlace = position.xz;
    vec4 edge = max(vec4(levels.z, 1.0 - levels.z, 1.0 - levels.w, levels.w) / 0.12, sides);
    vOwn = isBase > 0.5 ? 1.0 : smoothstep(0.0, 1.0, min(min(edge.x, edge.y), min(edge.z, edge.w))) * blend;
    vec4 seen = modelViewMatrix * vec4(position.x, mix(levels.y, levels.x, vOwn) * exaggeration, position.z, 1.0);
    vFar = length(seen.xyz);
    gl_Position = projectionMatrix * seen;
  }`;

const FRAGMENT = /* glsl */ `
  uniform sampler2D map, slope, parentMap, parentSlope;
  uniform vec4 holes[${HOLES}];
  uniform vec3 fog, sun;
  uniform float exaggeration, fogFrom, fogTo, isBase;
  varying vec2 vUv, vParentUv, vPlace;
  varying float vOwn, vFar;
  ${SEASONED}
  float chance(vec2 p) { return fract(sin(dot(mod(p, 289.0), vec2(12.9898, 78.233))) * 43758.5453); }
  float grain(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(chance(i), chance(i + vec2(1, 0)), f.x), mix(chance(i + vec2(0, 1)), chance(i + vec2(1, 1)), f.x), f.y);
  }
  void main() {
    for (int i = 0; i < ${HOLES}; i++) {
      vec4 hole = holes[i];
      if (vPlace.x > hole.x && vPlace.x < hole.z && vPlace.y > hole.y && vPlace.y < hole.w) discard;
    }
    vec3 color = texture2D(map, vUv).rgb;
    vec2 lean = texture2D(slope, vUv).rg;
    if (vOwn < 1.0) {
      color = mix(texture2D(parentMap, vParentUv).rgb, color, vOwn);
      lean = mix(texture2D(parentSlope, vParentUv).rg, lean, vOwn);
    }
    color = seasoned(color, 0.85 - 0.4 * smoothstep(0.05, 0.12, color.g - max(color.r, color.b))); // v lese prosvítají stromy
    float close = 1.0 - smoothstep(4.0, 14.0, vFar); // zblízka tráva, ne rozmazaný obrázek
    if (close > 0.0) color *= 1.0 + close * ((grain(vPlace * 45.0) - 0.5) * 0.1 + (grain(vPlace * 190.0) - 0.5) * 0.1 * (1.0 - smoothstep(1.0, 4.0, vFar)));
    float light = dot(normalize(vec3(-lean.x * exaggeration, 1.0, -lean.y * exaggeration)), sun) / sun.y;
    color *= mix(vec3(0.52, 0.55, 0.66), vec3(1.04, 1.0, 0.93), clamp(light * 0.92, 0.0, 1.35));
    float away = smoothstep(fogFrom, fogTo, vFar);
    if (isBase > 0.5) { // okraj mapy se rozpíjí do papíru
      vec2 side = pow(abs(vUv * 2.0 - 1.0), vec2(5.0));
      away = max(away, smoothstep(0.8, 0.97, pow(side.x + side.y, 0.2) + (grain(vUv * 26.0) + grain(vUv * 70.0) * 0.5 - 0.75) * 0.07));
    }
    gl_FragColor = vec4(mix(color, fog, away), 1.0 - away * away);
  }`;
