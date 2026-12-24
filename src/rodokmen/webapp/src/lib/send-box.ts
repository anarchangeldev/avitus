// Rámeček s formulářem příspěvku: stav odesílání pod tlačítky, společné pro „Pomozte nám“ a kartu žijícího.
import { deliver, sendFiles, sendMessage, type SendResult, type Subject } from './contribute.ts';
import { getViewer, mayContributeAbout } from './viewer.ts';

export const one = <T extends Element = HTMLElement>(root: ParentNode, selector: string) =>
  root.querySelector<T & Element>(selector)!;

export function say(box: HTMLElement, text: string, kind: '' | 'ok' | 'error' = '', login = false): void {
  const state = one(box, '.state');
  state.textContent = text;
  state.className = `state ${kind}`;
  if (!login) return;
  const link = Object.assign(document.createElement('a'), { href: '/prihlaseni/', textContent: 'Přihlas se' });
  state.append(' ', link);
}

/** Po dobu odesílání jsou tlačítka zamčená. */
export async function sending(box: HTMLElement, send: () => Promise<SendResult>): Promise<boolean> {
  const controls = [...box.querySelectorAll<HTMLButtonElement | HTMLInputElement>('button, input[type="file"]')];
  controls.forEach((control) => { control.disabled = true; });
  say(box, 'Odesílám…');
  const result = await send();
  controls.forEach((control) => { control.disabled = false; });
  if (result.ok) say(box, 'Děkujeme, odesláno ✔', 'ok');
  else say(box, result.message, 'error', result.login);
  return result.ok;
}

export function upload(box: HTMLElement, files: File[], subject: Subject): Promise<{ rest: File[]; result: SendResult }> {
  return sendFiles(files, subject, (done) => {
    if (files.length > 1) say(box, `Odesílám ${done + 1} z ${files.length}…`);
  });
}

/** Formulář se souborem a popiskem. Co po chybě zbylo, zůstane vybrané a jde poslat znovu. */
export function fileForm(form: HTMLFormElement, about: string | undefined, sent: () => void = () => {}): void {
  const picker = one<HTMLInputElement>(form, 'input[type="file"]');
  const caption = one<HTMLInputElement>(form, 'input[name="caption"]');
  let unsent: File[] = [];
  picker.addEventListener('change', () => { unsent = [...picker.files!]; say(form, ''); });
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!unsent.length) return say(form, 'Nejdřív vyber fotku nebo soubor.', 'error');
    const ok = await sending(form, async () => {
      const { rest, result } = await upload(form, unsent, { question: '', caption: caption.value, about });
      unsent = rest;
      if (result.ok) form.reset();
      return result;
    });
    if (ok) sent();
  });
}

/** Formuláře na kartě žijícího. */
export async function offerContribution(box: HTMLElement): Promise<void> {
  if (!mayContributeAbout(await getViewer())) return;
  const about = box.dataset.contribute!;
  fileForm(one<HTMLFormElement>(box, '.send-file'), about);
  const form = one<HTMLFormElement>(box, '.send-message');
  const text = one<HTMLTextAreaElement>(form, 'textarea');
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    void sending(form, () => deliver(text, () => sendMessage(text.value, about)));
  });
  box.hidden = false;
}
