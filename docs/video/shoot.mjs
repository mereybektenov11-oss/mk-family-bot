// node shoot.mjs [shots.js] [chat url]
// Real screens of the running chat page: every bubble comes from the bot itself. The pictures are embedded in one
// script, so that the video canvas stays readable when the page is opened from disk.
import { writeFileSync, readFileSync, mkdtempSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { browser, sleep } from './cdp.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const [, , out = path.join(here, 'shots.js'), url = 'http://127.0.0.1:8765/'] = process.argv;
const avatar = readFileSync(path.join(here, '../../app/static/avatar.svg')).toString('base64');
const shots = { avatar: `data:image/svg+xml;base64,${avatar}` };
const page = await browser(mkdtempSync(path.join(os.tmpdir(), 'video-shoot-')), 9333);
await page.send('Emulation.setDeviceMetricsOverride', { width: 420, height: 860, deviceScaleFactor: 2, mobile: true });

async function open() {
  await page.send('Page.navigate', { url });
  await page.until('document.readyState === "complete" && !!document.querySelector("textarea")');
  await page.run('sessionStorage.clear(); localStorage.clear()');
  await page.send('Page.reload');
  await sleep(600);
  await page.until('document.readyState === "complete" && !!document.querySelector("textarea")');
}

async function say(text) {
  const before = await page.run('document.querySelectorAll(".message.bot:not(.typing)").length');
  await page.run(`document.querySelector('textarea').value = ${JSON.stringify(text)}; document.querySelector('form').requestSubmit()`);
  await page.until(`document.querySelectorAll(".message.bot:not(.typing)").length > ${before} && !document.querySelector(".typing")`);
  console.log('>', text, '→', (await page.run('[...document.querySelectorAll(".message.bot")].pop().innerText')).replace(/\n+/g, ' | ').slice(0, 160));
}

async function shot(name) {
  // The guest's last message goes to the top, so the question and its answer are read together.
  await page.run(`(() => { const log = document.querySelector('#log'), mine = [...log.querySelectorAll('.guest')].pop();
    log.scrollTop = mine.offsetTop - log.offsetTop - 12; })()`);
  await sleep(700);
  const { data } = await page.send('Page.captureScreenshot', { format: 'png' });
  shots[name] = `data:image/png;base64,${data}`;
}

try {
  await open();
  await say('Нас двое, хотим азиатское, не острое, до 7 000 ₸');
  await shot('proposal');
  for (const text of ['первый', 'нет', 'доставка', 'город', 'ул. Тестовая, 1', 'как можно скорее', 'наличными']) await say(text);
  await say('а острое там есть?');
  await shot('heat');
  await say('да');
  await shot('confirmed');
  await say('где мой заказ?');
  await shot('after');
  await open();
  await say('хочу суши с омаром');
  await shot('absent');
  const rows = Object.entries(shots).map(([name, data]) => `  ${name}: '${data}',`).join('\n');
  writeFileSync(out, `// Real screens of the chat page, made by shoot.mjs.\nconst SHOTS = {\n${rows}\n};\n`);
} finally {
  await page.close();
}
