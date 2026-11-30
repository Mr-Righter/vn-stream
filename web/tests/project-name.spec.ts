import { mkdir, mkdtemp, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { apiData, mockEnvelope, renpyProjectFixture } from './api-fixtures.js';
import { test, expect } from './fixtures.js';

test('rename, cancel and restore an imported name through the game details', async ({
  page,
  request,
}) => {
  const inbox = resolve('../var/e2e/inbox');
  await mkdir(inbox, { recursive: true });
  const root = await mkdtemp(resolve(inbox, 'Rename-'));
  const suffix = root.slice(-6);
  const originalName = `Wrong title ${suffix}`;
  const customName = `A 改名テスト ${suffix}`;
  await mkdir(resolve(root, 'game'));
  await writeFile(resolve(root, 'game/script.rpy'), 'label start:\n    return\n');
  await writeFile(resolve(root, 'game/options.rpy'), `define config.name = _("${originalName}")\n`);
  const imported = await request.post('/api/v2/projects', { data: { path: root } });
  expect(imported.status(), await imported.text()).toBe(201);
  const game = apiData(await imported.json());
  expect(game.name).toBe(originalName);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/#projects/${game.project_id}`);
  const rename = page.getByRole('button', { name: '修改名称', exact: true });
  const dialog = page.getByRole('dialog', { name: '修改名称', exact: true });
  const input = dialog.getByRole('textbox', { name: '游戏名', exact: true });
  const save = dialog.getByRole('button', { name: '保存名称', exact: true });
  await expect(rename.locator('svg.lucide-pencil')).toBeVisible();
  await rename.click();
  await expect(input).toBeFocused();
  await expect(input).toHaveValue(originalName);
  await input.fill('Discard this name');
  await dialog.getByRole('button', { name: '取消', exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('heading', { name: originalName, exact: true })).toBeVisible();

  await rename.click();
  await expect(input).toHaveValue(originalName);
  await input.fill('   ');
  await save.click();
  await expect(dialog.getByRole('alert')).toContainText('请输入 1 到 512 个字符的单行名称');
  const endpoint = `**/api/v2/projects/${game.project_id}/name`;
  await page.route(endpoint, (route) =>
    route.fulfill({
      status: 400,
      json: mockEnvelope(
        route.request().url(),
        { error: { code: 'projects.nameWriteFailed' } },
        400,
      ),
    }),
  );
  await input.fill(customName);
  await save.click();
  await expect(dialog.getByRole('alert')).toContainText('无法保存游戏名称');
  await expect(input).toHaveValue(customName);
  await page.unroute(endpoint);
  await input.press('Enter');
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('heading', { name: customName, exact: true })).toBeVisible();

  await page.getByRole('button', { name: '返回游戏库', exact: true }).click();
  const search = page.getByRole('textbox', { name: '搜索游戏名称', exact: true });
  await search.fill(originalName);
  await expect(page.locator('.game-row')).toHaveCount(0);
  await search.fill(customName);
  await expect(page.locator('.letter')).toHaveText(['A']);
  await page.getByRole('button', { name: customName, exact: true }).click();
  await page.reload();
  await expect(page.getByRole('heading', { name: customName, exact: true })).toBeVisible();
  await rename.click();
  await dialog.getByRole('button', { name: '恢复自动名称', exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('heading', { name: originalName, exact: true })).toBeVisible();
});

test('a pending scan neither delays a rename nor restores the old name', async ({ page }) => {
  const original = renpyProjectFixture({ project_id: 'rename-race', name: 'Old title' });
  const discovered = renpyProjectFixture({ project_id: 'found-by-scan', name: 'Another game' });
  let catalog = [original];
  let beginScan!: () => void;
  let releaseScan!: () => void;
  const scanStarted = new Promise<void>((resolve) => {
    beginScan = resolve;
  });
  const scanPending = new Promise<void>((resolve) => {
    releaseScan = resolve;
  });
  await page.route('**/api/v2/projects', (route) => route.fulfill({ json: { data: catalog } }));
  await page.route('**/api/v2/projects/refresh', async (route) => {
    beginScan();
    await scanPending;
    catalog = [...catalog, discovered];
    await route.fulfill({
      json: {
        data: [original, discovered],
        discovery: { added_project_ids: [discovered.project_id] },
      },
    });
  });
  await page.route(`**/api/v2/projects/${original.project_id}/name`, (route) => {
    const { name } = route.request().postDataJSON();
    const updated = { ...original, name, custom_name: name };
    catalog = [updated];
    return route.fulfill({ json: { data: updated } });
  });

  await page.goto(`/#projects/${original.project_id}`);
  try {
    await page.getByRole('button', { name: '管理菜单' }).click();
    await page.locator('#refresh').click();
    await scanStarted;
    await page.getByRole('button', { name: '修改名称' }).click();
    await page.getByRole('textbox', { name: '游戏名', exact: true }).fill('Correct title');
    await page.getByRole('button', { name: '保存名称' }).click();
    await expect(page.getByRole('heading', { name: 'Correct title' })).toBeVisible();
  } finally {
    releaseScan();
  }
  await page.getByRole('button', { name: '返回游戏库' }).click();
  await expect(page.getByRole('button', { name: 'Another game', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Correct title', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Old title', exact: true })).toHaveCount(0);
});
