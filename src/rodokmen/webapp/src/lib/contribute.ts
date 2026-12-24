// Příspěvky od rodiny (rozhraní se službou, plán 6, bod 3). Autora doplní služba podle účtu.
// Popisek a název souboru jdou v hlavičkách, ne v adrese: adresu zapisuje log serveru.

export type SendResult = { ok: true } | { ok: false; message: string; login: boolean };

export interface Contribution {
  id: string;
  at: string;
  kind: 'answer' | 'message' | 'file';
  question: string | null;
  text: string;
  caption: string;
  name: string;
  /** K žijícímu: obsah se už ani odesílateli nevrací. */
  confidential?: boolean;
}

/** K čemu příspěvek patří; `about` je osoba, u jejíž karty se posílá. */
export interface Subject {
  question: string;
  caption: string;
  about?: string | undefined;
}

const MAX_FILE = 30 * 1024 * 1024;
const MAX_CAPTION = 500;
const MAX_NAME = 200;
const FAILED = 'Nepodařilo se odeslat, zkus to za chvíli.';

const refused = (message: string): Promise<SendResult> => Promise.resolve({ ok: false, message, login: false });

async function request(path: string, headers: Record<string, string>, body: BodyInit, limit: number): Promise<SendResult> {
  try {
    const response = await fetch(path, {
      method: 'POST', headers: { ...headers, 'X-Rodokmen': '1' }, body, signal: AbortSignal.timeout(limit),
    });
    if (response.ok) return { ok: true };
    const error = (await response.json().catch(() => null)) as { message?: unknown } | null;
    const message = typeof error?.message === 'string' ? error.message : FAILED;
    return { ok: false, message, login: response.status === 401 };
  } catch {
    return { ok: false, message: FAILED, login: false };
  }
}

const running = new Map<unknown, Promise<SendResult>>();

/** Druhé kliknutí během odesílání téže věci nic nepošle a dostane výsledek prvního. */
function once(key: unknown, send: () => Promise<SendResult>): Promise<SendResult> {
  let promise = running.get(key);
  if (!promise) {
    promise = send().finally(() => running.delete(key));
    running.set(key, promise);
  }
  return promise;
}

const post = (path: string, body: object) => {
  const text = JSON.stringify(body);
  return once(path + text, () => request(path, { 'Content-Type': 'application/json' }, text, 30_000));
};

export function sendAnswer(question: string, text: string, notRelevant: boolean): Promise<SendResult> {
  if (!notRelevant && !text.trim()) return refused('Napiš prosím odpověď, nebo zvol „Netýká se mě“.');
  return post('/api/odpoved', { question, text: text.trim(), not_relevant: notRelevant });
}

export function sendMessage(text: string, about?: string): Promise<SendResult> {
  if (!text.trim()) return refused('Napiš prosím nějaký text.');
  return post('/api/zprava', { text: text.trim(), ...(about && { about }) });
}

/** Proč soubor nejde poslat; `null` = jde. Služba počítá znaky, ne jednotky UTF-16. */
export function fileProblem(file: File, caption: string): string | null {
  if (file.size === 0) return `Soubor „${file.name}“ je prázdný.`;
  if (file.size > MAX_FILE) return `Soubor „${file.name}“ je moc velký (nejvýš 30 MB).`;
  if ([...caption.trim()].length > MAX_CAPTION) return `Popisek je moc dlouhý (nejvýš ${MAX_CAPTION} znaků).`;
  if ([...file.name.trim()].length > MAX_NAME) {
    return `Název souboru je moc dlouhý (nejvýš ${MAX_NAME} znaků). Přejmenuj ho a pošli znovu.`;
  }
  return null;
}

export function sendFile(file: File, subject: Subject): Promise<SendResult> {
  const problem = fileProblem(file, subject.caption);
  if (problem) return refused(problem);
  const headers: Record<string, string> = {};
  if (file.type) headers['Content-Type'] = file.type;
  const values = {
    Question: subject.question, Caption: subject.caption, Name: file.name.replace(/\p{Cc}/gu, ''), About: subject.about ?? '',
  };
  for (const [name, value] of Object.entries(values)) {
    if (value.trim()) headers[`X-Rodokmen-${name}`] = encodeURIComponent(value.trim().toWellFormed());
  }
  return once(file, () => request('/api/soubor', headers, file, 300_000));
}

/** Po jednom a jen po první chybu; `rest` jsou neodeslané, ať se nepošlou znovu ty, co už došly. */
export async function sendFiles(
  files: File[], subject: Subject, progress: (done: number) => void = () => {},
): Promise<{ rest: File[]; result: SendResult }> {
  for (const file of files) {
    const problem = fileProblem(file, subject.caption);
    if (problem) return { rest: files, result: { ok: false, message: problem, login: false } };
  }
  for (const [index, file] of files.entries()) {
    progress(index);
    const result = await sendFile(file, subject);
    if (!result.ok) return { rest: files.slice(index), result };
  }
  return { rest: [], result: { ok: true } };
}

/** Text v poli zůstane, dokud služba nepotvrdí uložení. */
export async function deliver(field: { value: string }, send: () => Promise<SendResult>): Promise<SendResult> {
  const result = await send();
  if (result.ok) field.value = '';
  return result;
}

async function read(path: string): Promise<unknown> {
  try {
    const response = await fetch(path);
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

export async function myContributions(): Promise<Contribution[] | null> {
  const body = await read('/api/prispevky');
  return Array.isArray(body) ? (body as Contribution[]) : null;
}

export async function answeredQuestions(): Promise<Set<string>> {
  const body = (await read('/api/otazky')) as { answered?: unknown } | null;
  return new Set(Array.isArray(body?.answered) ? (body.answered as string[]) : []);
}

/** `mine` je pořadí otázek z osobního souboru (nejbližší první); ostatní za nimi v původním pořadí. */
export function questionOrder(shown: string[], mine: string[]): string[] {
  const rank = (id: string) => (mine.includes(id) ? mine.indexOf(id) : mine.length);
  return [...shown].sort((a, b) => rank(a) - rank(b));
}
