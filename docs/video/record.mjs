// node record.mjs                        records mk-family-bot.mp4 with Chrome's own H.264 encoder
// node record.mjs <folder> 2,7.5,14      saves single frames of those seconds for a check
import { writeFileSync, mkdirSync, appendFileSync, mkdtempSync, readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { browser } from './cdp.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const [, , out = path.join(here, 'mk-family-bot.mp4'), frames] = process.argv;
const page = await browser(mkdtempSync(path.join(os.tmpdir(), 'video-chrome-')), 9444);
try {
  await page.send('Page.navigate', { url: `${pathToFileURL(path.join(here, 'index.html'))}?render` });
  await page.until('typeof window.seek === "function" && typeof ready !== "undefined"');
  await page.run('ready.then(() => document.fonts.ready).then(() => true)');
  if (frames) {
    mkdirSync(out, { recursive: true });
    for (const at of frames.split(',')) {
      const data = await page.run(`window.seek(${Number(at)}); document.querySelector('canvas').toDataURL('image/png')`);
      writeFileSync(`${out}/at-${at}.png`, Buffer.from(data.split(',')[1], 'base64'));
    }
  } else {
    await page.run(readFileSync(new URL('./encode.js', import.meta.url), 'utf8') + ';true');
    const result = await page.run('encode()');
    if (result.frames !== result.expected) throw new Error('lost frames: ' + JSON.stringify(result));
    const size = result.length;
    writeFileSync(out, '');
    const step = 4 * 1024 * 1024;
    for (let from = 0; from < size; from += step)
      appendFileSync(out, Buffer.from(await page.run(`window.__video.slice(${from}, ${from + step})`), 'base64'));
    console.log('recorded', result.frames, 'frames');
  }
} finally {
  await page.close();
}
