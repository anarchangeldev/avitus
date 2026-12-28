// Jedno sestavení = jedno vydání. Data určuje RODOKMEN_SITE_DATA, výstup RODOKMEN_SITE_DIST; vše, co sestavení píše,
// je odvozené od výstupní složky, aby šla obě vydání sestavit souběžně z jedné kopie šablony.
import { createHash } from 'node:crypto';
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { defineConfig } from 'astro/config';
import * as pagefind from 'pagefind';

import { fullPages } from './src/integrations/full-pages.ts';
import { browseData } from './src/lib/browse.ts';
import { riverPhotos } from './src/lib/card.ts';
import { riverLayout } from './src/lib/river.ts';

// Bez dat (astro check) se konfigurace jen načte; stránky bez nich spadnou v src/lib/data.ts.
const data = process.env.RODOKMEN_SITE_DATA;
const site = data ? JSON.parse(readFileSync(data, 'utf8')) : null;
const edition = site ? site.edition : 'prehled';
if (edition !== 'prehled' && edition !== 'vse') throw new Error(`Neznámé vydání v ${data}: ${edition}`);

// Astro dává mezivýstup sestavení s výstupem mimo projekt do společné složky `.astro/.prerender`, kde by se souběžná
// vydání přepsala (styl stránky jen pro „vše“ by skončil i v „přehledu“). Proto se staví uvnitř projektu a až hotový
// web se přenese do cíle.
const target = resolve(process.env.RODOKMEN_SITE_DIST || 'dist');
const cache = `./node_modules/.cache/rodokmen-${createHash('sha256').update(target).digest('hex').slice(0, 12)}`;
const staging = resolve(cache, 'out');

// Data stromu a vějířů jsou velká, prohlížeč je dostane jako soubory z `/_astro/` (import `#…?url`), jen když je potřebuje.
const files = {
  tree: resolve(cache, 'data/tree.json'), fans: resolve(cache, 'data/fans.json'), river: resolve(cache, 'data/river.json'),
  browse: resolve(cache, 'data/browse.json'),
};
if (site) {
  const lines = site.lines.filter((line) => line.founder.id)
    .map((line) => ({ root: line.founder.id, label: line.label, color: line.color }));
  const ancestors = Object.fromEntries(site.persons.map((person) => [person.id, person.ancestors]));
  mkdirSync(resolve(cache, 'data'), { recursive: true });
  writeFileSync(files.tree, JSON.stringify({ tree: site.tree, lines }));
  writeFileSync(files.river, JSON.stringify({ ...riverLayout(site.tree, lines), photos: riverPhotos(site), history: site.history.filter((one) => one.weight === 3) }));
  writeFileSync(files.fans, JSON.stringify(ancestors));
  if (edition === 'vse') writeFileSync(files.browse, JSON.stringify(browseData(site)));
  else rmSync(files.browse, { force: true });
}

// Voláním z kódu, ne příkazem v package.json: zápis proměnné v něm má každý shell jiný.
async function addSearch(folder) {
  const fine = ({ errors, ...rest }) => {
    if (errors.length) throw new Error(`Hledání na webu se nepodařilo připravit: ${errors.join('; ')}`);
    return rest;
  };
  try {
    const { index } = fine(await pagefind.createIndex());
    const { page_count: pages } = fine(await index.addDirectory({ path: folder }));
    if (!pages) throw new Error(`Hledání na webu nenašlo ve složce ${folder} žádnou stránku.`);
    fine(await index.writeFiles({ outputPath: resolve(folder, 'pagefind') }));
  } finally {
    await pagefind.close();
  }
}

const publish = {
  name: 'rodokmen-publish',
  hooks: {
    'astro:build:done': async () => {
      rmSync(target, { recursive: true, force: true });
      cpSync(staging, target, { recursive: true });
      rmSync(staging, { recursive: true, force: true });
      await addSearch(target);
    },
  },
};

const onlyFull = {
  name: 'rodokmen-pages-vse',
  hooks: {
    'astro:config:setup': ({ injectRoute }) => {
      const folder = fileURLToPath(new URL('./src/pages-vse', import.meta.url));
      for (const route of fullPages(folder)) injectRoute(route);
    },
  },
};

export default defineConfig({
  outDir: staging,
  cacheDir: `${cache}/astro`,
  trailingSlash: 'always',
  build: { format: 'directory' },
  integrations: edition === 'vse' ? [onlyFull, publish] : [publish],
  vite: {
    cacheDir: `${cache}/vite`,
    define: { __EDITION__: JSON.stringify(edition) },
    // Regulární výraz, aby se nahradil i import s `?url`.
    resolve: {
      alias: [
        { find: /^#tree-data/, replacement: files.tree }, { find: /^#fan-data/, replacement: files.fans },
        { find: /^#river-data/, replacement: files.river }, { find: /^#browse-data/, replacement: files.browse },
      ],
    },
    // CSP nedovoluje vložené skripty: nic se nesmí vložit do stránky.
    build: { assetsInlineLimit: 0 },
  },
});
