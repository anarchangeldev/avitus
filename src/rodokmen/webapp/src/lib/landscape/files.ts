// Soubory krajiny v /_astro/. Šablona má jen `base.json`; podrobné čtverce přidá při sestavení složka `krajina/`
// projektu a jejich názvy nesou střed: `near-50.00-15.00.json`. Bez nich si okolí obcí skládá prohlížeč (live/).
import { plane } from '../relief.ts';

const urls = import.meta.glob<string>('../../relief/*.json', { query: '?url', import: 'default', eager: true });

const SIZES = { mid: 64, near: 10 };

export interface Square {
  url: string;
  x: number;
  y: number;
  size: number;
}

const base = Object.entries(urls).find(([path]) => path.endsWith('/base.json'));
if (!base) throw new Error('krajina: chybí base.json');
export const baseUrl = base[1];

export const squares = (level: 'mid' | 'near'): Square[] => Object.entries(urls).flatMap(([path, url]) => {
  const found = new RegExp(`/${level}-(-?[\\d.]+)-(-?[\\d.]+)\\.json$`).exec(path);
  if (!found) return [];
  const [x, y] = plane(Number(found[2]), Number(found[1]));
  return [{ url, x: x - SIZES[level] / 2, y: y - SIZES[level] / 2, size: SIZES[level] }];
});
