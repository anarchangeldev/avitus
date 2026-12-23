// Stažené kousky mapy v zařízení návštěvníka: podruhé se nic nestahuje. Nejstarší se samy mažou.
const NAME = 'krajina-1';
const MOST = 700; // kousků, zhruba desítky MB
const DAYS = 30;

const opened: Promise<Cache | null> = typeof caches === 'undefined' ? Promise.resolve(null) : caches.open(NAME).catch(() => null);
const coming = new Map<string, Promise<ArrayBuffer>>();
let added = 0;

/** Zaseknutý požadavek se zkusí znovu, pokaždé trpělivěji; pomalé připojení, které něco posílá, se nechá být. */
async function ask(url: string, wait: number, tries: number): Promise<{ status: number; body: ArrayBuffer }> {
  const own = new AbortController();
  let timer = 0;
  const alive = () => {
    clearTimeout(timer);
    timer = self.setTimeout(() => own.abort(new Error(`neodpovídá ${new URL(url).host}`)), wait);
  };
  try {
    alive();
    const answer = await fetch(url, { signal: own.signal, credentials: 'omit', referrerPolicy: 'no-referrer' });
    const parts: Uint8Array<ArrayBuffer>[] = [];
    const reader = answer.body?.getReader();
    for (let got = await reader?.read(); got && !got.done; got = await reader!.read()) {
      parts.push(got.value);
      alive();
    }
    return { status: answer.status, body: await new Blob(parts).arrayBuffer() };
  } catch (error) {
    if (tries < 2) throw error;
  } finally {
    clearTimeout(timer);
  }
  return ask(url, wait * 2, tries - 1);
}

/** `key` = stálá adresa kousku; `url` se smí měnit, když má služba v adrese datum. */
export function piece(key: string, url: string, wait = 2500, tries = 3): Promise<ArrayBuffer> {
  const known = coming.get(key); // sousední čtverce chtějí tytéž kousky
  if (known) return known;
  const made = bring(key, url, wait, tries).finally(() => coming.delete(key));
  coming.set(key, made);
  return made;
}

async function bring(key: string, url: string, wait: number, tries: number): Promise<ArrayBuffer> {
  const cache = await opened;
  const held = await cache?.match(key).catch(() => undefined);
  if (held && Date.now() - Number(held.headers.get('x-at')) < DAYS * 86_400_000) return held.arrayBuffer();
  let answer: { status: number; body: ArrayBuffer };
  try {
    answer = await ask(url, wait, tries);
  } catch (error) {
    if (held) return held.arrayBuffer(); // starý kousek je lepší než žádný
    throw error;
  }
  if (answer.status === 404) return new ArrayBuffer(0); // tady nic není
  if (answer.status !== 200) throw new Error(`${answer.status} ${new URL(url).host}`);
  const { body } = answer;
  if (cache) void cache.put(key, new Response(body.slice(0), { headers: { 'x-at': String(Date.now()) } })).then(tidy, () => {}); // plný disk nevadí
  return body;
}

async function tidy(): Promise<void> {
  if (++added % 40) return;
  const cache = await opened;
  const keys = (await cache?.keys()) ?? [];
  await Promise.all(keys.slice(0, Math.max(keys.length - MOST, 0)).map((key) => cache!.delete(key)));
}
