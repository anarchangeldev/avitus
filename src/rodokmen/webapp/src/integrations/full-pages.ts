import { existsSync, readdirSync } from 'node:fs';
import { join, sep } from 'node:path';

/** Stránky jen pro „vše“: každý `.astro` ve složce je stránka, jméno s `_` na začátku ne (jako `src/pages`). */
export function fullPages(folder: string): { pattern: string; entrypoint: string }[] {
  if (!existsSync(folder)) return [];
  return readdirSync(folder, { recursive: true, encoding: 'utf8' })
    .filter((file) => file.endsWith('.astro') && !file.split(sep).some((part) => part.startsWith('_')))
    .sort()
    .map((file) => ({
      pattern: `/${file.slice(0, -'.astro'.length).split(sep).join('/')}`.replace(/\/index$/, '') || '/',
      entrypoint: join(folder, file),
    }));
}
