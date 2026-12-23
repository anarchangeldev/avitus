// Krajina mapy: čtverce výšek a pokryvu z `src/relief/` (vyrábí je scripts/relief.py z otevřených dat);
// podrobné čtverce patří projektu, do pracovní kopie šablony je přidá sestavení webu ze složky `krajina/`.
// Rovina je Mercatorova v kilometrech, na 50° severní šířky ve skutečné velikosti; x na východ, y na sever.

/** Čáry: [x, y, x, y…] v setinách buňky od severozápadního rohu. */
type Lines = number[][];

export interface ReliefFile {
  x: number; // jihozápadní roh
  y: number;
  size: number;
  cells: number;
  step: number; // metrů na jedničku výšky
  heights: string[]; // řádky od severu; rozdíly proti předchozímu bodu, první proti řádku nad ním
  cover: string[]; // 0 louka, 1 les, 2 pole, 3 zástavba, 4 voda, 5 holá půda
  rivers?: Lines;
  streams?: Lines;
  borders?: Lines;
  roads?: Lines;
  tracks?: Lines;
  rails?: Lines;
  waters?: Lines; // břehy vodních ploch
  houses?: number[][]; // [x, y, šířka, hloubka, úhel, 1 = kostel, výška] v metrech od jihozápadního rohu; výška jen někde
}

/** Co zbude po přečtení: rozměry, čáry a domy. */
export type ReliefShape = Omit<ReliefFile, 'heights' | 'cover'>;

export interface Relief {
  file: ReliefShape;
  points: number; // na straně
  heights: Float32Array; // metry
  cover: Uint8Array;
}

/** Kdo krajinu nakreslil a za jakých podmínek (stejně v scripts/relief.py). */
export const SOURCES = [
  { name: 'OpenStreetMap', note: 'domy, cesty, potoky a polohy obcí – © přispěvatelé OpenStreetMap, licence ODbL', url: 'https://www.openstreetmap.org/copyright' },
  { name: 'OpenFreeMap', note: 'dlaždice mapy, © OpenMapTiles, data z OpenStreetMap', url: 'https://openfreemap.org' },
  { name: 'ČÚZK', note: 'terén a výška porostu v Česku – DMR 5G a DMP 1G, © ČÚZK, licence CC BY 4.0', url: 'https://geoportal.cuzk.gov.cz/' },
  { name: 'Mapterhorn', note: 'výšky mimo Česko a v okolí', url: 'https://mapterhorn.com/attribution' },
  { name: 'Copernicus DEM', note: 'výšky – produced using Copernicus WorldDEM-30 © DLR e.V. 2010–2014 and © Airbus Defence and Space GmbH 2014–2018 provided under COPERNICUS by the European Union and ESA; all rights reserved', url: 'https://doi.org/10.5270/ESA-c5d3d65' },
  { name: 'ESA WorldCover', note: 'lesy a pole – © ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium, licence CC BY 4.0', url: 'https://esa-worldcover.org/' },
  { name: 'Natural Earth', note: 'velké řeky a hranice států – volné dílo', url: 'https://www.naturalearthdata.com/' },
];

const SCALE = Math.cos((50 * Math.PI) / 180) * 6378.137;

export function plane(lon: number, lat: number): [number, number] {
  return [SCALE * ((lon * Math.PI) / 180), SCALE * Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360))];
}

export function readRelief(file: ReliefFile): Relief {
  const points = file.cells + 1;
  if (file.heights.length !== points || file.cover.length !== points) throw new Error('krajina: chybí řádky');
  const heights = new Float32Array(points * points);
  const cover = new Uint8Array(points * points);
  let first = 0;
  for (let row = 0; row < points; row++) {
    const steps = file.heights[row]!.split(' ');
    const kinds = file.cover[row]!;
    if (steps.length !== points || kinds.length !== points) throw new Error('krajina: krátký řádek');
    let value = first;
    for (let col = 0; col < points; col++) {
      value += Number(steps[col]);
      if (col === 0) first = value;
      heights[row * points + col] = value * file.step;
      cover[row * points + col] = kinds.charCodeAt(col) - 48;
    }
    if (Number.isNaN(value)) throw new Error('krajina: výška není číslo');
  }
  return { file, points, heights, cover };
}

export function heightAt({ file, points, heights }: Relief, x: number, y: number): number {
  const place = (value: number) => Math.min(Math.max(value, 0), 1) * file.cells;
  const [col, row] = [place((x - file.x) / file.size), place((file.y + file.size - y) / file.size)];
  const [c, r] = [Math.min(Math.floor(col), file.cells - 1), Math.min(Math.floor(row), file.cells - 1)];
  const [u, v] = [col - c, row - r];
  const at = r * points + c;
  return (heights[at]! * (1 - u) + heights[at + 1]! * u) * (1 - v) + (heights[at + points]! * (1 - u) + heights[at + points + 1]! * u) * v;
}

/** Čtverec, který má bod nejblíž středu; u kraje už ne. -1 = žádný. */
export function wanted(squares: { x: number; y: number; size: number }[], x: number, y: number, within = 0.49): number {
  let [best, least] = [-1, within];
  squares.forEach((square, i) => {
    const off = Math.max(Math.abs(x - square.x - square.size / 2), Math.abs(y - square.y - square.size / 2)) / square.size;
    if (off < least) [best, least] = [i, off];
  });
  return best;
}

/** Čtverce, které si prohlížeč skládá sám, leží těsně vedle sebe: strana v km a buněk na straně. */
export const GRID = { near: { size: 4, cells: 240 }, mid: { size: 32, cells: 192 } };

export interface GridSquare { url: string; x: number; y: number; size: number }

/** Čtverec pravidelné mřížky, ve kterém bod leží. */
export function gridSquare(level: 'mid' | 'near', x: number, y: number): GridSquare {
  const { size } = GRID[level];
  const [i, j] = [Math.floor(x / size), Math.floor(y / size)];
  return { url: `${level}-${i}-${j}`, x: i * size, y: j * size, size };
}

/** Čtverec pod bodem a po něm sousedé do vzdálenosti `reach` od bodu `ahead`, nejbližší první. */
export function gridAround(level: 'mid' | 'near', [x, y]: [number, number], ahead: [number, number], reach: number, most: number): GridSquare[] {
  const { size } = GRID[level];
  const home = gridSquare(level, x, y);
  const steps = Math.ceil(reach / size) + 1;
  const found: { square: GridSquare; far: number }[] = [];
  for (let i = -steps; i <= steps; i++) for (let j = -steps; j <= steps; j++) {
    const square = gridSquare(level, ahead[0] + i * size, ahead[1] + j * size);
    const far = Math.hypot(Math.max(square.x - ahead[0], 0, ahead[0] - square.x - size), Math.max(square.y - ahead[1], 0, ahead[1] - square.y - size));
    const middle = Math.hypot(square.x + size / 2 - ahead[0], square.y + size / 2 - ahead[1]);
    if (far < reach && square.url !== home.url) found.push({ square, far: middle });
  }
  return [home, ...found.sort((a, b) => a.far - b.far).slice(0, most - 1).map(({ square }) => square)];
}

/** Náhoda, která vyjde pokaždé stejně (mulberry32): stromy nesmějí při každé návštěvě přeskočit jinam. */
export function seeded(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
