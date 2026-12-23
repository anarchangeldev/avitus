// „To jsem já“ (rozhraní se službou, plán 6, bod 2a).
import { getViewer } from './viewer.ts';

/** Doplní sestavení (astro.config.mjs); v „přehledu“ tím kód se seznamem osob z balíčku vypadne. */
declare const __EDITION__: 'prehled' | 'vse';

export interface FreePerson {
  id: string;
  name: string;
  relation: string;
}

export type ClaimResult = { ok: true } | { ok: false; message: string };

const UNREACHABLE = 'Nepodařilo se spojit se serverem. Zkus to za chvíli znovu.';

const isFreePerson = (value: unknown): value is FreePerson => typeof value === 'object' && value !== null
  && ['id', 'name', 'relation'].every((key) => typeof (value as Record<string, unknown>)[key] === 'string');

export async function freePersons(): Promise<FreePerson[]> {
  if (typeof __EDITION__ !== 'undefined' && __EDITION__ === 'prehled') return [];
  if ((await getViewer())?.level !== 'vse') return [];
  try {
    const response = await fetch('/api/osoby');
    const body: unknown = response.ok ? await response.json() : null;
    return Array.isArray(body) && body.every(isFreePerson) ? body : [];
  } catch {
    return [];
  }
}

let sending: Promise<ClaimResult> | null = null;

async function post(path: string, body: object): Promise<ClaimResult> {
  try {
    const response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Rodokmen': '1' },
      body: JSON.stringify(body),
    });
    if (response.ok) {
      location.reload();
      return { ok: true };
    }
    const error = (await response.json()) as { message?: unknown } | null;
    return { ok: false, message: typeof error?.message === 'string' ? error.message : UNREACHABLE };
  } catch {
    return { ok: false, message: UNREACHABLE };
  }
}

/** Druhé kliknutí během odesílání nic nepošle a dostane výsledek prvního. */
const once = (path: string, body: object) => (sending ??= post(path, body).finally(() => { sending = null; }));

export const claimPerson = (id: string): Promise<ClaimResult> => once('/api/ja/osoba', { person: id });
export const describeMyself = (text: string): Promise<ClaimResult> => once('/api/ja/kdo-jsem', { text });
