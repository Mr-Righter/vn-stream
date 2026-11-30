import { copyFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { randomUUID } from 'node:crypto';
import { test, expect, type Page } from './fixtures.js';

const windowsRoot = process.env.VN_STREAM_WINDOWS_GAME_ROOT;
const fixtureRoot = process.env.VN_STREAM_WINDOWS_FIXTURES;

async function frameColor(page: Page) {
  return page.evaluate(() => {
    const video = document.querySelector<HTMLVideoElement>('#videoStream');
    if (!video?.videoWidth || !video.videoHeight) return null;
    const canvas = document.createElement('canvas');
    canvas.width = 1;
    canvas.height = 1;
    const context = canvas.getContext('2d')!;
    context.drawImage(video, video.videoWidth / 2, video.videoHeight / 2, 1, 1, 0, 0, 1, 1);
    const [red, green, blue] = context.getImageData(0, 0, 1, 1).data;
    if (red > 130 && green < 90 && blue < 90) return 'red';
    if (green > 130 && red < 90 && blue < 90) return 'green';
    if (blue > 130 && red < 90 && green < 90) return 'blue';
    return null;
  }).catch((error: unknown) => {
    // The player can navigate once it learns the initial Wine window size.
    if (error instanceof Error && error.message.includes('Execution context was destroyed')) return null;
    throw error;
  });
}

for (const bits of [32, 64]) {
  test(`Wine ${bits}-bit video, audio, input, reconnect and prefix persistence`, async ({
    page,
    context,
    request,
  }) => {
    test.setTimeout(160000);
    test.skip(!windowsRoot || !fixtureRoot, 'Set the Windows fixture and mounted game directories');
    const name = `Wine-${bits}-${randomUUID().slice(0, 8)}`;
    const root = resolve(windowsRoot!, name);
    mkdirSync(root);
    copyFileSync(resolve(fixtureRoot!, `fixture${bits}.exe`), resolve(root, 'Game.EXE'));
    const scan = await request.post('/api/v2/projects/refresh');
    expect(scan.ok()).toBe(true);
    const { data, discovery } = await scan.json();
    const game = data.find((item: { name: string }) => item.name === name);
    expect(discovery.added_project_ids).toContain(game.project_id);
    expect(game.windows_launch.candidates).toEqual([
      { architecture: bits === 32 ? 'x86' : 'x86_64', path: 'Game.EXE' },
    ]);
    const endpoint = `/api/v2/projects/${game.project_id}`;
    const selected = await request.put(`${endpoint}/launch-entry`, {
      data: { entry: 'Game.EXE' },
    });
    expect(selected.ok()).toBe(true);
    await context.addInitScript(() => {
      const target = window as Window & { wineAudio: AnalyserNode[] };
      target.wineAudio = [];
      const connect = AudioNode.prototype.connect;
      const observed = new WeakSet<AudioNode>();
      AudioNode.prototype.connect = function (destination: AudioNode, ...args: number[]) {
        const result = connect.call(this, destination, ...args);
        if (destination === this.context.destination && !observed.has(this)) {
          observed.add(this);
          const analyser = this.context.createAnalyser();
          connect.call(this, analyser);
          target.wineAudio.push(analyser);
        }
        return result;
      };
    });
    async function start() {
      const response = await request.post(`${endpoint}/start`, { data: {} });
      expect(response.ok(), await response.text()).toBe(true);
      const { data: session } = await response.json();
      await page.goto(`/?session=${session.session_id}`);
      return session;
    }
    async function stop() {
      const response = await request.post('/api/v2/session/stop');
      expect(response.ok()).toBe(true);
      const { data: session } = await response.json();
      expect(session.state).toBe('stopped');
    }
    try {
      const session = await start();
      await expect.poll(() => frameColor(page), { timeout: 90000 }).toBe('red');
      const box = (await page.locator('#videoStream').boundingBox())!;
      await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
      await expect.poll(() => frameColor(page)).toBe('green');
      await expect
        .poll(() =>
          page.evaluate(() => {
            const target = window as Window & { wineAudio: AnalyserNode[] };
            return target.wineAudio.some((analyser) => {
              const samples = new Float32Array(analyser.fftSize);
              analyser.getFloatTimeDomainData(samples);
              return samples.some((sample) => Math.abs(sample) > 0.01);
            });
          }),
        )
        .toBe(true);
      await page.keyboard.press('s');
      await expect.poll(() => frameColor(page)).toBe('blue');
      await page.reload();
      await expect.poll(() => frameColor(page), { timeout: 15000 }).toBe('blue');
      const { data: resumed } = await (await request.get('/api/v2/session')).json();
      expect(resumed.session_id).toBe(session.session_id);
      await stop();
      await expect(page).toHaveURL(/\/library\//);
      expect((await start()).session_id).not.toBe(session.session_id);
      await expect.poll(() => frameColor(page), { timeout: 30000 }).toBe('blue');
    } finally {
      await stop();
    }
  });
}
