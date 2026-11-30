import { test, expect, type Page } from '@playwright/test';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { mockEnvelope, renpyProjectFixture } from './api-fixtures.js';

const gameId = 'windows-saves-fixture';
const savesPath = `/api/v2/projects/${gameId}/windows-saves`;
const game = renpyProjectFixture({
  project_id: gameId,
  name: 'Windows save fixture',
  engine_id: 'windows',
  engine_display_name: 'Windows',
  capabilities: {
    assets: false,
    save_management: false,
    save_editing: false,
    save_migration: false,
    native_actions: false,
    uses_original_engine_version: false,
    exit_mode: 'process',
    windows_save_import: true,
  },
});
const targets = [
  { id: 'b'.repeat(32), label: 'save' },
  { id: 'c'.repeat(32), label: 'Documents/Game/save' },
];
const listing = { targets, bundled_target: targets[0].id, prefix_ready: true, writable: true };
const savesHash = `/#projects/${gameId}/saves`;
const preview = {
  target_label: 'save',
  files: [
    { path: 'progress.dat', size_bytes: 6, conflict: true },
    { path: 'slots/slot1.dat', size_bytes: 4, conflict: false },
  ],
  revision: 'd'.repeat(64),
};

test.beforeEach(async ({ page }) => {
  const login = await page.request.post('/api/v2/auth/login', {
    data: { username: 'player', password: 'browser-test-only' },
  });
  expect(login.ok()).toBe(true);
});

async function setup(page: Page, project = game, session: unknown = { state: 'stopped' }) {
  await page.route('**/api/v2/projects', (route) =>
    route.fulfill({ json: mockEnvelope(route.request().url(), [project]) }),
  );
  await page.route('**/api/v2/session', (route) =>
    route.fulfill({ json: mockEnvelope(route.request().url(), session) }),
  );
}

test('a bundled all-CG import shows its changes before applying and offers a backup', async ({
  page,
}) => {
  await setup(page);
  await page.route(`**${savesPath}`, (route) => route.fulfill({ json: { data: listing } }));
  await page.route(`**${savesPath}/uploads/active`, (route) =>
    route.fulfill({ json: { data: null } }),
  );
  await page.route(`**${savesPath}/preview`, (route) => {
    expect(route.request().postDataJSON()).toMatchObject({ source: 'bundled' });
    return route.fulfill({ json: { data: preview } });
  });
  const attempts: string[] = [];
  await page.route(`**${savesPath}/apply`, (route) => {
    const body = route.request().postDataJSON();
    expect(body).toMatchObject({
      source: 'bundled',
      revision: preview.revision,
      request_id: expect.any(String),
    });
    attempts.push(body.request_id);
    if (attempts.length === 1) return route.abort('connectionreset');
    return route.fulfill({ json: { data: { backup_id: 'backup', imported: 2 } } });
  });
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto(`/#projects/${gameId}`);
  await page.getByRole('radio', { name: '存档', exact: true }).locator('..').click();
  await expect(page).toHaveURL(new RegExp(`#projects/${gameId}/saves$`));
  await page.getByRole('button', { name: /导入随包存档.*全 CG/ }).click();
  await expect(page.getByText('progress.dat', { exact: true })).toBeVisible();
  await expect(page.getByText('覆盖', { exact: true })).toBeVisible();
  await expect(page.getByText('slots/slot1.dat', { exact: true })).toBeVisible();
  await expect(page.getByText('新增', { exact: true })).toBeVisible();
  expect(attempts).toHaveLength(0);
  const apply = page.getByRole('button', { name: '确认导入', exact: true });
  await apply.click();
  await expect(page.getByRole('alert').filter({ hasText: '连接失败，请重试' })).toBeVisible();
  await apply.click();
  await expect(page.getByRole('link', { name: '下载备份', exact: true })).toHaveAttribute(
    'href',
    new RegExp(`${savesPath}/backups/backup$`),
  );
  expect(attempts).toEqual([attempts[0], attempts[0]]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('a personal save folder sends a relative manifest and changing destination clears preview', async ({
  page,
}, testInfo) => {
  await setup(page);
  await page.route(`**${savesPath}`, (route) =>
    route.fulfill({ json: { data: { ...listing, bundled_target: null } } }),
  );
  const uploadId = 'a'.repeat(32);
  const uploadPath = `${savesPath}/uploads`;
  let state: 'manifest' | 'uploading' | 'complete' = 'manifest';
  let offset = 0;
  const file = { file_id: 'save-file', path: 'slot.sav', size_bytes: 4, offset_bytes: 0 };
  const snapshot = () => ({
    upload_id: uploadId,
    name: 'my-save',
    file_count: 1,
    total_bytes: 4,
    uploaded_bytes: offset,
    chunk_bytes: 8 * 1024 * 1024,
    manifest_count: state === 'manifest' ? 0 : 1,
    manifest_bytes: state === 'manifest' ? 0 : 4,
    state,
    files: state === 'manifest' ? [] : [{ ...file, offset_bytes: offset }],
    next_cursor: null,
  });
  await page.route(`**${uploadPath}**`, (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const suffix = url.pathname.slice(uploadPath.length);
    if (suffix === '/active') return route.fulfill({ json: { data: null } });
    if (!suffix) {
      expect(request.postDataJSON()).toEqual({ name: 'my-save', file_count: 1, total_bytes: 4 });
      return route.fulfill({ status: 201, json: { data: snapshot() } });
    }
    if (suffix.endsWith('/manifest')) {
      expect(request.postDataJSON()).toEqual({
        batch_id: '0',
        files: [{ path: 'slot.sav', size_bytes: 4 }],
      });
    }
    if (suffix.endsWith('/seal')) state = 'uploading';
    if (suffix.endsWith('/files/save-file')) {
      expect(url.searchParams.get('offset_bytes')).toBe('0');
      expect(request.postDataBuffer()?.toString()).toBe('save');
      offset = 4;
      return route.fulfill({ json: { data: { ...file, offset_bytes: offset } } });
    }
    if (suffix.endsWith('/complete')) state = 'complete';
    return route.fulfill({ json: { data: snapshot() } });
  });
  const reviewed: string[] = [];
  await page.route(`**${savesPath}/preview`, (route) => {
    expect(state).toBe('complete');
    const body = route.request().postDataJSON();
    expect(body).toMatchObject({ source: 'upload', upload_id: uploadId });
    reviewed.push(body.target_id);
    const target = targets.find(({ id }) => id === body.target_id)!;
    return route.fulfill({ json: { data: { ...preview, target_label: target.label } } });
  });
  await page.route(`**${savesPath}/apply`, (route) => {
    expect(route.request().postDataJSON()).toMatchObject({
      source: 'upload',
      upload_id: uploadId,
      target_id: targets[0].id,
      revision: preview.revision,
    });
    return route.fulfill({ json: { data: { backup_id: null, imported: 2 } } });
  });

  const folder = testInfo.outputPath('my-save');
  await mkdir(folder, { recursive: true });
  await writeFile(join(folder, 'slot.sav'), 'save');
  await page.goto(savesHash);
  await expect(page.getByRole('button', { name: /导入随包存档/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '选择存档文件夹', exact: true })).toBeEnabled();
  await page.locator('#windows-saves input[type=file][webkitdirectory]').setInputFiles(folder);
  const destination = page.getByRole('combobox', { name: '存档目标目录' });
  await destination.click();
  await page.getByRole('option', { name: targets[1].label, exact: true }).click();
  const previewButton = page.getByRole('button', { name: '预览导入', exact: true });
  await previewButton.click();
  await expect(page.getByText(/检查将导入 Documents\/Game\/save/)).toBeVisible();
  const confirm = page.getByRole('button', { name: '确认导入', exact: true });
  await expect(confirm).toBeVisible();
  await destination.click();
  await page.getByRole('option', { name: targets[0].label, exact: true }).click();
  await expect(confirm).toHaveCount(0);
  await previewButton.click();
  await confirm.click();
  await expect(page.getByText(/已导入 2 个文件/)).toBeVisible();
  await expect(page.getByRole('link', { name: '下载备份', exact: true })).toHaveCount(0);
  expect(reviewed).toEqual([targets[1].id, targets[0].id]);
});

test('a running Windows game keeps its save tab and disables import', async ({ page }) => {
  await setup(page, game, { state: 'running', project_id: gameId });
  await page.route(`**${savesPath}`, (route) =>
    route.fulfill({ json: { data: { ...listing, writable: false } } }),
  );
  await page.route(`**${savesPath}/uploads/active`, (route) =>
    route.fulfill({ json: { data: null } }),
  );
  await page.goto(savesHash);
  await expect(page.getByRole('radio', { name: '存档', exact: true })).toBeChecked();
  await expect(page.getByText(/请先停止游戏/)).toBeVisible();
  await expect(page.getByRole('button', { name: /导入随包存档.*全 CG/ })).toBeDisabled();
  await expect(page.getByRole('button', { name: '选择存档文件夹', exact: true })).toBeDisabled();
});

test('retrying an unavailable save tab shows the uninitialized prefix hint', async ({ page }) => {
  await setup(page);
  await page.route(`**${savesPath}/uploads/active`, (route) =>
    route.fulfill({ json: { data: null } }),
  );
  let requests = 0;
  await page.route(`**${savesPath}`, (route) => {
    requests++;
    if (requests === 1) return route.abort('connectionreset');
    return route.fulfill({
      json: { data: { targets: [], bundled_target: null, writable: true, prefix_ready: false } },
    });
  });
  await page.goto(savesHash);
  await page.getByRole('button', { name: '重试', exact: true }).click();
  await expect(page.getByText(/请先启动游戏一次以初始化 Windows 环境/)).toBeVisible();
  await expect(page.getByRole('button', { name: '选择存档文件夹', exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: /导入随包存档/ })).toHaveCount(0);
});

test('an unsupported engine ignores the saves deep link', async ({ page }) => {
  await setup(page, {
    ...game,
    engine_id: 'ons',
    engine_display_name: 'ONScripter',
    capabilities: { ...game.capabilities, windows_save_import: false },
  });
  let requests = 0;
  await page.route(`**${savesPath}**`, (route) => {
    requests++;
    return route.abort();
  });
  await page.goto(savesHash);
  await expect(page.locator('#details .badges')).toContainText('ONScripter');
  await expect(page.getByRole('radio', { name: '存档', exact: true })).toHaveCount(0);
  expect(requests).toBe(0);
});
