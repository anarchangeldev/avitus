// Data jednoho vydání při sestavení. V prohlížeči se neimportuje (celý web by skončil v balíčku).
import { readFileSync } from 'node:fs';

import type { PersonPage, SiteData } from '../generated/site-data';

export { href } from './format.ts';

const path = process.env.RODOKMEN_SITE_DATA;
if (!path) throw new Error('Chybí RODOKMEN_SITE_DATA – cesta k datům vydání.');

export const site = JSON.parse(readFileSync(path, 'utf8')) as SiteData;
export const isFull = site.edition === 'vse';

const persons = new Map(site.persons.map((page) => [page.id, page]));
export const person = (id: string): PersonPage | undefined => persons.get(id);
