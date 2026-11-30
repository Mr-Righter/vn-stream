import { expect, test, type Page } from '@playwright/test';
import { mockEnvelope, renpyProjectFixture } from './api-fixtures.js';

const gameId = 'native-save-fixture';
const saves = `/api/v2/projects/${gameId}/save-files`;
const imports = `/api/v2/projects/${gameId}/windows-saves`;
const gameURL = `/#projects/${gameId}/saves`;
const target = { id: 'target', label: 'savedata', scope: 'project' };
const slot = {
  id: 'slot-1',
  name: 'save1.dat',
  path: 'savedata/save1.dat',
  scope: 'project',
  kind: 'slot',
  slot: 1,
  modified_at: '2025-02-03T04:05:06Z',
  size_bytes: 512,
  has_thumbnail: true,
};

function project(engine: 'ons' | 'krkr' | 'windows') {
  const canManage = engine !== 'windows';
  return renpyProjectFixture({
    project_id: gameId,
    engine_id: engine,
    engine_display_name: engine,
    capabilities: {
      assets: canManage,
      save_management: false,
      save_editing: false,
      save_migration: false,
      windows_save_import: !canManage,
      save_view: true,
      save_file_management: canManage,
      native_actions: false,
      exit_mode: 'process',
      uses_original_engine_version: false,
    },
  });
}

async function setup(
  page: Page,
  engine: 'ons' | 'krkr' | 'windows',
  session: unknown = { state: 'stopped' },
) {
  const auth = await page.request.post('/api/v2/auth/login', {
    data: { username: 'player', password: 'browser-test-only' },
  });
  expect(auth.ok()).toBe(true);
  await page.route('**/api/v2/projects', (route) =>
    route.fulfill({ json: mockEnvelope(route.request().url(), [project(engine)]) }),
  );
  await page.route('**/api/v2/session', (route) =>
    route.fulfill({ json: mockEnvelope(route.request().url(), session) }),
  );
  await page.route(`**${saves}/uploads/active`, (route) => route.fulfill({ json: { data: null } }));
}

function listing(entries: unknown[] = [slot]) {
  return { entries, targets: [target], writable: true, truncated: false };
}

test('a running ONS game can browse and download saves, while writes stay disabled', async ({
  page,
}) => {
  await setup(page, 'ons', { state: 'running', project_id: gameId, session_id: 'session' });
  await page.route(`**${saves}`, (route) => route.fulfill({ json: { data: listing() } }));
  await page.route(`**${saves}/slot-1/thumbnail**`, (route) =>
    route.fulfill({
      contentType: 'image/png',
      body: Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+bTXsAAAAASUVORK5CYII=',
        'base64',
      ),
    }),
  );
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto(gameURL);
  const viewer = page.getByRole('region', { name: '已识别的存档' });
  await expect(viewer.getByText('savedata/save1.dat', { exact: true })).toBeVisible();
  await expect(viewer.getByText('档位 1', { exact: true })).toBeVisible();
  await expect(viewer.locator('img')).toHaveJSProperty('naturalWidth', 1);
  await expect(viewer.getByRole('link', { name: '下载', exact: true })).toHaveAttribute(
    'href',
    new RegExp(`${saves}/slot-1/download$`),
  );
  await expect(viewer.getByRole('button', { name: '选择存档文件' })).toBeDisabled();
  await expect(viewer.getByRole('button', { name: '删除存档' })).toBeDisabled();
  await expect(page.getByRole('radio', { name: '存档', exact: true })).toBeChecked();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('native uploads stage a flat manifest before showing the changes to confirm', async ({
  page,
}) => {
  await setup(page, 'ons');
  await page.route(`**${saves}`, (route) => route.fulfill({ json: { data: listing() } }));
  const uploadId = 'a'.repeat(32);
  let state: 'manifest' | 'uploading' | 'complete' = 'manifest';
  const entries = [
    { file_id: 'thumb', path: 'save1.bmp', size_bytes: 3, offset_bytes: 0 },
    { file_id: 'save', path: 'save1.dat', size_bytes: 4, offset_bytes: 0 },
  ];
  const snapshot = () => ({
    upload_id: uploadId,
    name: 'save1.bmp',
    file_count: 2,
    total_bytes: 7,
    uploaded_bytes: entries.reduce((total, file) => total + file.offset_bytes, 0),
    chunk_bytes: 8 * 1024 * 1024,
    manifest_count: state === 'manifest' ? 0 : 2,
    manifest_bytes: state === 'manifest' ? 0 : 7,
    state,
    files: state === 'manifest' ? [] : entries,
    next_cursor: null,
  });
  await page.route(`**${saves}/uploads**`, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const suffix = url.pathname.slice(`${saves}/uploads`.length);
    if (suffix === '/active') return route.fulfill({ json: { data: null } });
    if (!suffix) {
      expect(request.postDataJSON()).toMatchObject({ file_count: 2, total_bytes: 7 });
      return route.fulfill({ status: 201, json: { data: snapshot() } });
    }
    if (suffix.endsWith('/manifest'))
      expect(request.postDataJSON()).toEqual({
        batch_id: '0',
        files: entries.map(({ path, size_bytes }) => ({ path, size_bytes })),
      });
    if (suffix.endsWith('/seal')) state = 'uploading';
    const file = entries.find(({ file_id }) => suffix.endsWith(`/files/${file_id}`));
    if (file) {
      expect(url.searchParams.get('offset_bytes')).toBe('0');
      expect(request.postDataBuffer()?.length).toBe(file.size_bytes);
      file.offset_bytes = file.size_bytes;
      return route.fulfill({ json: { data: file } });
    }
    if (suffix.endsWith('/complete')) state = 'complete';
    return route.fulfill({ json: { data: snapshot() } });
  });
  const revision = 'd'.repeat(64);
  await page.route(`**${saves}/upload-preview`, (route) => {
    expect(state).toBe('complete');
    expect(route.request().postDataJSON()).toEqual({ upload_id: uploadId, target_id: target.id });
    return route.fulfill({
      json: {
        data: {
          target_label: 'savedata',
          files: [
            { path: 'save1.dat', size_bytes: 4, action: 'replace' },
            { path: 'save1.bmp', size_bytes: 3, action: 'add' },
          ],
          system: false,
          revision,
        },
      },
    });
  });
  let applied = false;
  await page.route(`**${saves}/upload`, (route) => {
    expect(route.request().postDataJSON()).toMatchObject({
      upload_id: uploadId,
      target_id: target.id,
      revision,
      request_id: expect.any(String),
    });
    applied = true;
    return route.fulfill({ json: { data: { backup_id: 'original' } } });
  });
  await page.goto(gameURL);
  await expect(page.getByRole('button', { name: '选择存档文件' })).toBeEnabled();
  await page.locator('#native-save-files input[type=file]').setInputFiles([
    { name: 'save1.dat', mimeType: 'application/octet-stream', buffer: Buffer.from('save') },
    { name: 'save1.bmp', mimeType: 'image/bmp', buffer: Buffer.from('bmp') },
  ]);
  await page.getByRole('combobox', { name: '存档目标目录' }).click();
  await page.getByRole('option', { name: 'savedata', exact: true }).click();
  await page.getByRole('button', { name: '预览上传', exact: true }).click();
  const review = page.getByRole('dialog');
  await expect(review.getByText('save1.dat', { exact: true })).toBeVisible();
  await expect(review.getByText('覆盖', { exact: true })).toBeVisible();
  await expect(review.getByText('新增', { exact: true })).toBeVisible();
  expect(applied).toBe(false);
  await review.getByRole('button', { name: '确认上传' }).click();
  await expect(page.getByRole('link', { name: '下载备份', exact: true })).toHaveAttribute(
    'href',
    new RegExp(`${saves}/backups/original$`),
  );
  expect(applied).toBe(true);
});

test('deleting a KAG system save lists associated files and preserves the request on retry', async ({
  page,
}) => {
  await setup(page, 'krkr');
  const system = {
    ...slot,
    id: 'system',
    name: 'datasu.ksd',
    path: 'savedata/datasu.ksd',
    kind: 'system',
    slot: null,
    has_thumbnail: false,
  };
  let removed = false;
  await page.route(`**${saves}`, (route) =>
    route.fulfill({ json: { data: listing(removed ? [] : [system]) } }),
  );
  const revision = 'e'.repeat(64);
  await page.route(`**${saves}/system/delete-preview`, (route) =>
    route.fulfill({
      json: {
        data: {
          target_label: 'savedata',
          files: [
            { path: 'datasu.ksd', action: 'remove', size_bytes: 32 },
            { path: 'datasu~.ksd', action: 'remove', size_bytes: 28 },
          ],
          revision,
          system: true,
        },
      },
    }),
  );
  const attempts: string[] = [];
  await page.route(`**${saves}/system`, async (route) => {
    expect(route.request().method()).toBe('DELETE');
    const body = route.request().postDataJSON();
    expect(body.revision).toBe(revision);
    attempts.push(body.request_id);
    if (attempts.length === 1) return route.abort('connectionreset');
    removed = true;
    return route.fulfill({ json: { data: { backup_id: 'removed-system' } } });
  });
  await page.goto(gameURL);
  await page.getByRole('button', { name: '删除存档' }).click();
  const review = page.getByRole('dialog');
  await expect(review.getByText(/系统存档的更改可能影响/)).toBeVisible();
  await expect(review.getByText('datasu~.ksd', { exact: true })).toBeVisible();
  expect(attempts).toHaveLength(0);
  const confirm = review.getByRole('button', { name: '确认删除' });
  await confirm.click();
  await expect(review.getByRole('alert').filter({ hasText: '连接失败，请重试' })).toBeVisible();
  await confirm.click();
  await expect(page.getByText('未识别到可查看的存档。', { exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: '下载备份', exact: true })).toHaveAttribute(
    'href',
    new RegExp(`${saves}/backups/removed-system$`),
  );
  expect(attempts).toEqual([expect.any(String), attempts[0]]);
});

test('the Windows list remains read-only and refreshes after an existing import', async ({
  page,
}) => {
  await setup(page, 'windows');
  const windowsSave = (id: string, name: string, kind: string, index: number | null) => ({
    ...slot,
    id,
    name,
    path: `Documents/Game/SaveData/${name}`,
    scope: 'wine',
    kind,
    slot: index,
    has_thumbnail: false,
  });
  const recognized = [
    windowsSave('auto', 'AutoSaveData0.svd', 'auto', 0),
    windowsSave('manual', 'SaveData2.svd', 'slot', 2),
    windowsSave('system', 'SystemData.dat', 'system', null),
  ];
  const importedFile = {
    id: 'unrecognized',
    name: 'progress.bin',
    path: 'Documents/Game/SaveData/progress.bin',
    scope: 'wine',
    modified_at: '2025-02-03T04:05:06Z',
    size_bytes: 930,
  };
  let imported = false;
  await page.route(`**${saves}`, (route) =>
    route.fulfill({
      json: {
        data: imported ? { ...listing(recognized), imported_entries: [importedFile] } : listing([]),
      },
    }),
  );
  const windowsTarget = 'f'.repeat(32);
  await page.route(`**${imports}`, (route) =>
    route.fulfill({
      json: {
        data: {
          targets: [{ id: windowsTarget, label: 'Documents/ESCUDE/save' }],
          bundled_target: windowsTarget,
          writable: true,
          prefix_ready: true,
        },
      },
    }),
  );
  await page.route(`**${imports}/uploads/active`, (route) =>
    route.fulfill({ json: { data: null } }),
  );
  await page.route(`**${imports}/preview`, (route) =>
    route.fulfill({
      json: {
        data: {
          target_label: 'Documents/ESCUDE/save',
          files: [{ path: 'game_data.sys', size_bytes: 512, conflict: false }],
          revision: 'f'.repeat(64),
        },
      },
    }),
  );
  await page.route(`**${imports}/apply`, (route) => {
    imported = true;
    return route.fulfill({ json: { data: { imported: 1, backup_id: null } } });
  });
  await page.goto(gameURL);
  const viewer = page.getByRole('region', { name: '已识别的存档' });
  const importedViewer = page.getByRole('region', { name: '已导入文件' });
  await expect(viewer.getByText('未识别到可查看的存档。', { exact: true })).toBeVisible();
  await expect(importedViewer).toHaveCount(0);
  await page.getByRole('button', { name: /导入随包存档.*全 CG/ }).click();
  await page.getByRole('button', { name: '确认导入', exact: true }).click();
  await expect(viewer.getByRole('listitem')).toHaveText([
    /AutoSaveData0\.svd.*自动存档/,
    /SaveData2\.svd.*档位 2/,
    /SystemData\.dat.*全局数据/,
  ]);
  await expect(importedViewer.getByText(importedFile.path, { exact: true })).toBeVisible();
  await expect(importedViewer.getByText('Wine 用户目录', { exact: true })).toBeVisible();
  await expect(viewer.getByText(importedFile.path, { exact: true })).toHaveCount(0);
  await expect(importedViewer.getByRole('link', { name: '下载', exact: true })).toHaveCount(0);
  await expect(importedViewer.getByRole('button', { name: '删除存档' })).toHaveCount(0);
  await expect(importedViewer.locator('img')).toHaveCount(0);
  await expect(viewer.getByRole('link', { name: '下载', exact: true })).toHaveCount(0);
  await expect(viewer.getByRole('button', { name: '选择存档文件' })).toHaveCount(0);
  await expect(viewer.getByRole('button', { name: '删除存档' })).toHaveCount(0);
  expect(
    await viewer.evaluate((section) =>
      Boolean(
        section.compareDocumentPosition(document.querySelector('#windows-saves')!) &
        Node.DOCUMENT_POSITION_FOLLOWING,
      ),
    ),
  ).toBe(true);
});

test('Windows displays existing imported files when no format is recognized', async ({ page }) => {
  await setup(page, 'windows');
  await page.route(`**${saves}`, (route) =>
    route.fulfill({
      json: {
        data: {
          ...listing([]),
          imported_entries: [
            {
              id: 'raw',
              name: 'progress.bin',
              path: 'savedata/progress.bin',
              scope: 'project',
              modified_at: '2025-02-03T04:05:06Z',
              size_bytes: 930,
            },
          ],
        },
      },
    }),
  );
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto(gameURL);
  const imported = page.getByRole('region', { name: '已导入文件' });
  await expect(imported.getByText('savedata/progress.bin', { exact: true })).toBeVisible();
  await expect(imported.getByText('游戏目录', { exact: true })).toBeVisible();
  await expect(page.getByText('未识别到可查看的存档。', { exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
