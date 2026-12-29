// A small DevTools client for the installed Chrome: no packages needed (Node has WebSocket).
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import path from 'node:path';

const CHROME = process.env.CHROME ?? 'C:/Program Files/Google/Chrome/Application/chrome.exe';
export const sleep = ms => new Promise(done => setTimeout(done, ms));

export async function browser(profile, port) {
  mkdirSync(profile, { recursive: true });
  const child = spawn(CHROME, [
    '--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${path.resolve(profile)}`,
    '--no-first-run', '--no-default-browser-check', '--hide-scrollbars', '--autoplay-policy=no-user-gesture-required',
    '--disable-background-timer-throttling', '--disable-renderer-backgrounding', 'about:blank',
  ], { stdio: 'ignore' });
  let target;
  for (let i = 0; i < 100 && !target; i++) {
    await sleep(200);
    try {
      target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === 'page');
    } catch {}
  }
  if (!target) throw new Error('Chrome did not start');
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((done, fail) => { socket.onopen = done; socket.onerror = fail; });
  let id = 0;
  const waiting = new Map();
  socket.onmessage = event => {
    const message = JSON.parse(event.data);
    const call = waiting.get(message.id);
    if (!call) return;
    waiting.delete(message.id);
    message.error ? call.fail(new Error(message.error.message)) : call.done(message.result);
  };
  const send = (method, params = {}) => new Promise((done, fail) => {
    waiting.set(++id, { done, fail });
    socket.send(JSON.stringify({ id, method, params }));
  });
  const run = async expression => {
    const result = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description ?? 'script failed');
    return result.result.value;
  };
  const until = async (expression, ms = 20000) => {
    for (let waited = 0; waited < ms; waited += 150) {
      if (await run(expression)) return;
      await sleep(150);
    }
    throw new Error(`timed out: ${expression}`);
  };
  const close = async () => {
    try { await send('Browser.close'); } catch {}
    socket.close();
    await sleep(500);
    child.kill();
  };
  return { send, run, until, close };
}
