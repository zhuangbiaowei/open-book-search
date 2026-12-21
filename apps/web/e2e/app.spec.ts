import { expect, test } from "@playwright/test";

// 6 条主路径 E2E（对应开发计划 M4：Web E2E）。
// 数据由 scripts/seed_e2e.py 写入：一部被两个源归并的《Pride and Prejudice》、一部《The Jungle Book》。

test("1. 首页搜索：输入关键词并提交后展示结果与获取方式", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /找到任何一本书/ })).toBeVisible();
  await page.getByLabel("搜索图书").fill("pride and prejudice");
  await page.getByRole("button", { name: "搜索" }).click();
  await expect(page).toHaveURL(/\/search\?q=pride/);
  const firstResult = page.locator("main ul > li").first();
  await expect(firstResult.getByRole("link", { name: "Pride and Prejudice", exact: true })).toBeVisible();
  await expect(firstResult.getByText("免费下载").first()).toBeVisible();
  await expect(firstResult.getByText("免费在线阅读").first()).toBeVisible();
  await expect(firstResult.getByText("格式：epub")).toBeVisible();
});

test("2. 获取方式筛选：免费下载有结果，商业购买无结果", async ({ page }) => {
  await page.goto("/search?q=pride&access_type=free_download");
  await expect(page.getByRole("link", { name: "Pride and Prejudice", exact: true })).toBeVisible();

  await page.goto("/search?q=pride&access_type=purchase");
  await expect(page.getByText("没有找到匹配的图书")).toBeVisible();
});

test("3. 搜索结果进入详情页：展示版本、获取入口与元数据来源", async ({ page }) => {
  await page.goto("/search?q=pride+and+prejudice");
  await page.getByRole("link", { name: "Pride and Prejudice", exact: true }).click();

  await expect(page).toHaveURL(/\/works\//);
  await expect(page.getByRole("heading", { name: "版本与获取入口" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "元数据来源" })).toBeVisible();

  const accessLinks = page.getByRole("link", { name: /前往获取/ });
  await expect(accessLinks.first()).toBeVisible();
  expect(await accessLinks.count()).toBeGreaterThanOrEqual(2);
  expect(await accessLinks.first().getAttribute("href")).toBeTruthy();
  await expect(page.getByText("免费在线阅读").first()).toBeVisible();
  await expect(page.getByText("元数据来源").first()).toBeVisible();
});

test("4. 报告入口失效：提交反馈后给出确认提示", async ({ page }) => {
  await page.goto("/search?q=pride+and+prejudice");
  await page.getByRole("link", { name: "Pride and Prejudice", exact: true }).click();

  await page.getByRole("button", { name: "报告入口失效" }).first().click();
  await expect(page.getByText("已收到反馈，我们会复核该入口")).toBeVisible();
});

test("5. 数据源页：展示数据源清单与能力声明", async ({ page }) => {
  await page.goto("/sources");
  await expect(page.getByRole("heading", { name: "数据源", exact: true })).toBeVisible();
  await expect(page.getByText("共 8 个已注册数据源")).toBeVisible();
  await expect(page.getByRole("heading", { name: /Project Gutenberg/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /DOAB/ })).toBeVisible();
  await expect(page.getByText(/OAI-PMH 批量同步/).first()).toBeVisible();
});

test("6. 空结果与未知著作 404", async ({ page }) => {
  await page.goto("/search?q=zzzznotfound");
  await expect(page.getByText("没有找到匹配的图书")).toBeVisible();

  const response = await page.goto("/works/DOES_NOT_EXIST");
  expect(response?.status()).toBe(404);
  await expect(page.getByText(/404|could not be found/i).first()).toBeVisible();
});
