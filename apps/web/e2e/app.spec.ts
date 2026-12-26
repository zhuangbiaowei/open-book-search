import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

// 主路径 E2E（对应开发计划 M4：Web E2E）。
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
  await expect(page.getByLabel("仅显示可下载")).toBeVisible();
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
  await expect(page.getByRole("heading", { name: "获取这本书" })).toBeVisible();
  await expect(page.getByRole("heading", { name: /版本与获取入口/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "元数据来源" })).toBeVisible();
  await expect(page.getByText("查看资源详情页").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "重新验证入口" })).toBeVisible();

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
  await expect(page.getByText("共 12 个已注册数据源")).toBeVisible();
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


test("7. 仅书目信息著作：明确展示暂未找到可用获取入口且不伪造链接", async ({ page }) => {
  await page.goto("/search?q=The+Jungle+Book");
  await page.getByRole("link", { name: "The Jungle Book", exact: true }).click();
  await expect(page).toHaveURL(/\/works\//);
  await expect(page.getByRole("heading", { name: "获取这本书" })).toBeVisible();
  await expect(page.getByText("暂未找到可用获取入口")).toBeVisible();
  await expect(page.getByText("这不代表这本书没有电子版")).toBeVisible();
  // 仅书目信息入口不会被标记成免费下载
  await expect(page.getByText("免费下载").first()).not.toBeVisible();
});


test("8. 旧 Swarmholler 入口重定向到统一搜索并保留查询词", async ({ page }) => {
  await page.goto("/swarmholler?q=Pride+and+Prejudice");
  await expect(page).toHaveURL(/\/search\?q=Pride/);
  await expect(page.getByLabel("搜索图书")).toHaveValue("Pride and Prejudice");
  await expect(page.getByRole("link", { name: "Swarmholler" })).toHaveCount(0);
});


// 下载按钮回归：从 Swarmholler 连接器读取本地 SQLite 夹具，经入库/API 到真实前端下载按钮，
// 再点击触发本机 CLI。fixture/假 CLI 由 scripts/seed_e2e.py 生成，不使用已组装好的 API 响应。
const CLI_LOG =
  process.env.OBS_E2E_CLI_LOG ||
  path.resolve(__dirname, "../../../tests/.e2e-swarmholler/cli-invocations.jsonl");

function clearCliLog() {
  fs.rmSync(CLI_LOG, { force: true });
}

function readCliInvocations(): string[][] {
  if (!fs.existsSync(CLI_LOG)) return [];
  return fs
    .readFileSync(CLI_LOG, "utf8")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => JSON.parse(line) as string[]);
}

test("9. 下载按钮回归：同书名同作者不同格式资源交换顺序后仍保留且只下载正确资源", async ({
  page,
}) => {
  const scenarios = [
    {
      title: "Download Button Regression Alpha",
      // Alpha：连接器内先返回可下载 EPUB，再返回不可下载 PDF
      downloadableFormat: "epub",
      md5: "11111111111111111111111111111111",
      sourceId: "libgenrs:fiction:90001",
      downloadOptions: 1,
    },
    {
      title: "Download Button Regression Beta",
      // Beta：连接器内先返回不可下载 PDF，再返回可下载 EPUB（交换资源返回顺序）
      downloadableFormat: "epub",
      md5: "22222222222222222222222222222222",
      sourceId: "libgenrs:fiction:90004",
      downloadOptions: 1,
    },
    {
      title: "Download Button Regression Gamma",
      // Gamma：books EPUB 不可下载（位于第一位），libgen PDF 可下载（位于第二位），
      // 两个资源都返回下载选项，前端必须保留两项并选中可用项。
      downloadableFormat: "pdf",
      md5: "44444444444444444444444444444444",
      sourceId: "libgenrs:nonfiction:90005",
      downloadOptions: 2,
    },
  ];

  for (const scenario of scenarios) {
    clearCliLog();
    await page.goto(`/search?q=${encodeURIComponent(scenario.title)}`);
    const resultLink = page.getByRole("link", { name: scenario.title, exact: true });
    await expect(resultLink).toBeVisible();
    await resultLink.click();
    await expect(page).toHaveURL(/\/works\//);

    // 两个同书名、同作者、不同格式的资源都必须保留在详情页
    const resources = page.getByTestId("work-resource");
    await expect(resources).toHaveCount(2);
    await expect(page.locator('[data-testid="work-resource"][data-resource-format="epub"]')).toHaveCount(1);
    await expect(page.locator('[data-testid="work-resource"][data-resource-format="pdf"]')).toHaveCount(1);

    // 仅其中一个资源处于可下载状态，按钮必须绑定到该 resource_id
    const downloadable = page.locator(
      '[data-testid="work-resource"][data-download-available="true"]',
    );
    await expect(downloadable).toHaveCount(1);
    await expect(downloadable).toHaveAttribute("data-resource-format", scenario.downloadableFormat);
    const expectedResourceId = await downloadable.getAttribute("data-resource-id");
    expect(expectedResourceId).toBeTruthy();

    const downloadRoot = page.locator("[data-selected-resource-id]");
    await expect(downloadRoot).toHaveAttribute(
      "data-selected-resource-id",
      expectedResourceId ?? "",
    );
    await expect(downloadRoot).toHaveAttribute(
      "data-download-options",
      String(scenario.downloadOptions),
    );

    const selector = page.getByLabel("选择下载版本");
    if (scenario.downloadOptions > 1) {
      await expect(selector).toBeVisible();
      await expect(selector).toHaveValue(expectedResourceId ?? "");
      await expect(selector.locator("option")).toHaveCount(scenario.downloadOptions);
      await expect(selector.locator("option:disabled")).toHaveCount(1);
      // 下拉框只显示格式名，不重复展示书名
      const optionLabels = await selector.locator("option").allTextContents();
      expect(optionLabels.join(" ")).not.toContain(scenario.title);
      expect(optionLabels.join(" ")).toContain("EPUB");
      expect(optionLabels.join(" ")).toContain("PDF");
    } else {
      await expect(selector).toHaveCount(0);
    }

    // 页面加载与搜索（包括连接器读取/入库）不得调用 CLI
    expect(readCliInvocations()).toEqual([]);

    const [request] = await Promise.all([
      page.waitForRequest(
        (req) => req.method() === "POST" && req.url().includes("/api/v1/resources/"),
      ),
      page.getByRole("button", { name: "下载", exact: true }).click(),
    ]);
    expect(new URL(request.url()).pathname).toBe(
      `/api/v1/resources/${expectedResourceId}/download`,
    );

    await expect(page.getByText(/已下载并校验/)).toBeVisible({ timeout: 15_000 });

    // 点击后仅调用一次 CLI，且参数来自正确资源的内部下载映射
    const calls = readCliInvocations();
    expect(calls).toHaveLength(1);
    const args = calls[0];
    expect(args).toContain("--get");
    expect(args[args.indexOf("--get") + 1]).toBe(scenario.md5);
    expect(args[args.indexOf("--source-id") + 1]).toBe(scenario.sourceId);
  }
});


test("10. 长时间无进展不自动失败，超过阈值出现取消按钮并可取消", async ({ page }) => {
  clearCliLog();
  const title = "Download Button Regression Delta";
  await page.goto(`/search?q=${encodeURIComponent(title)}`);
  await page.getByRole("link", { name: title, exact: true }).click();
  await expect(page).toHaveURL(/\/works\//);

  const [startResponse] = await Promise.all([
    page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        response.url().includes("/api/v1/resources/"),
    ),
    page.getByRole("button", { name: "下载", exact: true }).click(),
  ]);
  expect(startResponse.ok()).toBeTruthy();
  const job = (await startResponse.json()) as { job_id: string };

  // 超过配置阈值（E2E 中为 1 秒）无文件增长后出现“取消”，任务仍保持下载中
  const cancelButton = page.getByRole("button", { name: "取消", exact: true });
  await expect(cancelButton).toBeVisible({ timeout: 5_000 });
  await page.waitForTimeout(1_500);
  await expect(cancelButton).toBeVisible();
  await expect(page.getByText(/下载失败/)).toHaveCount(0);

  await cancelButton.click();
  await expect(page.getByText("已取消下载")).toBeVisible();
  await expect(page.getByRole("button", { name: "重新下载", exact: true })).toBeVisible();
  const poll = await page.request.get(`/api/v1/swarmholler/jobs/${job.job_id}`);
  expect(poll.ok()).toBeTruthy();
  expect(((await poll.json()) as { status: string }).status).toBe("cancelled");
});
