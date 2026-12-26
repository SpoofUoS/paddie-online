/* 정적 HTTP 서버에서 실행해 사진 업로드·변환·다운로드 결과를 검증한다. */
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium, webkit, firefox } = require(process.env.PADDIE_PLAYWRIGHT_MODULE || "playwright");
const url = process.env.PADDIE_TEST_URL || "http://127.0.0.1:18880/pages/";
const folder = path.resolve(process.env.PADDIE_TEST_FIXTURES || ".cache/pages-browser-results");
const results = [];

async function ready(page) {
  await page.waitForFunction(() => document.querySelector("#runtime-status")?.textContent === "사진은 이 기기에서 처리됩니다", null, { timeout: 90000 });
}

async function clear(page) {
  if (await page.locator("#clear-button").isEnabled()) await page.locator("#clear-button").click();
}

async function checkbox(page, selector, checked) {
  const input = page.locator(selector);
  if (await input.isChecked() !== checked) await input.locator("..").click();
  assert.equal(await input.isChecked(), checked);
}

async function configure(page, options = {}) {
  await page.locator(`.mode-button[data-mode="${options.mode || "webp"}"]`).click();
  await checkbox(page, "#keep-exif", true);
  await checkbox(page, "#keep-icc", true);
  await checkbox(page, "#lossless", !!options.lossless);
  if ((options.mode || "webp") === "webp") await checkbox(page, "#exact", !!options.exact);
  await page.locator("#resolution-mode").selectOption(options.resize ? "long" : "original");
  if (options.resize) await page.locator("#resize-size").fill(String(options.resize_size));
  if (options.size_limit_mb) {
    const count = [1, 2, 3, 5, 10, 15, 20, 30, 40, 50].indexOf(options.size_limit_mb);
    await page.locator("#webp-size-limit").press("Home");
    for (let index = 0; index < count; index++) await page.locator("#webp-size-limit").press("ArrowRight");
  }
  if (options.mode === "frame") {
    await page.locator("#frame-layout").selectOption(options.frame_layout || "bottom");
    await page.locator("#frame-format").selectOption(options.format || "webp");
    await page.locator("#frame-caption").fill(options.caption || "");
  }
}

async function processFile(page, source, name, options = {}) {
  await clear(page);
  await configure(page, options);
  await page.locator("#file-input").setInputFiles(path.join(folder, source));
  await saveProcessed(page, source, name, options);
}

async function saveProcessed(page, source, name, options) {
  await page.locator("#process-button").click();
  await page.waitForFunction(() => ["완료", "오류"].includes(document.querySelector(".file-status")?.textContent), null, { timeout: 180000 });
  assert.equal(await page.locator(".file-status").textContent(), "완료", await page.locator("#toast").textContent());
  await page.waitForFunction(() => !document.querySelector("#process-button").disabled);
  const event = page.waitForEvent("download");
  await page.locator(".download-button").click();
  const download = await event;
  const output = `${name}.${download.suggestedFilename().split(".").pop()}`;
  await download.saveAs(path.join(folder, output));
  results.push({ source, output, options });
  console.log(JSON.stringify({ case: name, dimensions: await page.locator("#preview-size").textContent() }));
}

async function offlineCase(page, context) {
  await clear(page);
  await configure(page, { mode: "frame" });
  const bytes = [...await fs.readFile(path.join(folder, "sample.jpg"))];
  await page.evaluate(data => {
    const transfer = new DataTransfer();
    transfer.items.add(new File([new Uint8Array(data)], "sample.jpg", { type: "image/jpeg" }));
    const input = document.querySelector("#file-input");
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }, bytes);
  await context.setOffline(true);
  await saveProcessed(page, "sample.jpg", "offline", { mode: "frame" });
  await context.setOffline(false);
}

async function conversionCases(page) {
  for (const suffix of ["jpg", "png", "tif", "heic", "avif"]) {
    await processFile(page, `sample.${suffix}`, `convert-${suffix}`);
  }
  await processFile(page, "alpha.png", "lossless-exact", { lossless: true, exact: true });
  await processFile(page, "alpha.webp", "webp-exact", { lossless: true, exact: true });
  await processFile(page, "sample.jpg", "resize", { resize: true, resize_axis: "long", resize_size: 320 });
  for (const layout of ["bottom", "full", "square", "four-five", "none"]) {
    await processFile(page, "sample.jpg", `frame-${layout}`, { mode: "frame", frame_layout: layout });
  }
  for (const format of ["jpeg", "png"]) {
    await processFile(page, "sample.jpg", `frame-${format}`, { mode: "frame", format });
  }
  await processFile(page, "sample.jpg", "frame-korean", { mode: "frame", caption: "서울의 사진 · 니콘 ℤ f · α7C II" });
  await page.screenshot({ path: path.join(folder, "desktop.png"), fullPage: true });
}

async function errorAndZipCases(page) {
  for (const source of ["wrong.jpg", "broken.jpg"]) {
    await clear(page);
    await page.locator("#file-input").setInputFiles(path.join(folder, source));
    await page.locator("#process-button").click();
    await page.waitForFunction(() => document.querySelector(".file-status")?.textContent === "오류");
  }
  await processFile(page, "sample.jpg", "after-error");
  await clear(page);
  await page.locator("#file-input").setInputFiles([path.join(folder, "sample.jpg"), path.join(folder, "사진.jpg")]);
  await page.locator("#process-button").click();
  await page.waitForFunction(() => [...document.querySelectorAll(".file-status")].every(node => node.textContent === "완료"));
  const zipEvent = page.waitForEvent("download");
  await page.locator("#download-all").click();
  await (await zipEvent).saveAs(path.join(folder, "batch.zip"));
}

async function mainCases(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
  const page = await context.newPage();
  const failures = [];
  const photoRequests = [];
  page.on("pageerror", error => failures.push(error.message));
  context.on("request", request => {
    if (request.method() !== "GET" || new URL(request.url()).pathname.includes("/api/")) photoRequests.push(request.url());
  });
  await page.goto(url, { waitUntil: "networkidle" });
  await ready(page);
  assert.ok(await page.locator("#logo-select option").count() >= 28);
  await conversionCases(page);
  if (process.env.PADDIE_TEST_ENGINE === "webkit") {
    console.log("WebKit의 오프라인 Blob 읽기는 별도 진단으로 확인하며 온라인 기능을 검증합니다.");
  } else await offlineCase(page, context);
  await errorAndZipCases(page);
  assert.deepEqual(photoRequests, [], "사진을 보내는 네트워크 요청이 생겼습니다.");
  assert.deepEqual(failures, [], "화면 오류가 생겼습니다.");
  await context.close();
}

async function cancelAndRetry(browser) {
  const page = await browser.newPage();
  await page.goto(url);
  await ready(page);
  await page.locator("#file-input").setInputFiles(path.join(folder, "sixty-mp.jpg"));
  await page.locator("#process-button").click();
  await page.locator("#cancel-button").click();
  await page.waitForFunction(() => !document.querySelector("#process-button").disabled);
  assert.equal(await page.locator(".file-status").textContent(), "대기");
  await processFile(page, "sample.jpg", "after-cancel");
  await page.close();
}

async function startupRetry(browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  await context.route("**/worker.js", route => route.fulfill({ status: 503, body: "초기 내려받기 실패 시험" }));
  await page.goto(url);
  await page.locator("#runtime-retry").waitFor({ state: "visible", timeout: 60000 });
  await context.unroute("**/worker.js");
  await page.locator("#runtime-retry").click();
  await ready(page);
  await processFile(page, "sample.jpg", "after-startup-error");
  await context.close();
}

async function mobileCase(browser) {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, deviceScaleFactor: 2 });
  await page.goto(url);
  await ready(page);
  await processFile(page, "sample.heic", "mobile-heic", { mode: "frame" });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(folder, "mobile.png"), fullPage: true });
  await page.close();
}

async function largeCases(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
  await page.goto(url);
  await ready(page);
  for (const [source, name, mode] of [["sixty-mp.jpg", "60mp", "webp"], ["150-mp.jpg", "150mp", "webp"], ["150-mp.jpg", "150mp-frame", "frame"]]) {
    await processFile(page, source, name, { mode, size_limit_mb: 1 });
  }
  await page.close();
}

(async () => {
  const engine = { chromium, webkit, firefox }[process.env.PADDIE_TEST_ENGINE || "chromium"];
  const browser = await engine.launch({ headless: true });
  try {
    if (process.env.PADDIE_TEST_LARGE) await largeCases(browser);
    else {
      await mainCases(browser);
      await cancelAndRetry(browser);
      await startupRetry(browser);
      await mobileCase(browser);
    }
    await fs.writeFile(path.join(folder, process.env.PADDIE_TEST_LARGE ? "large-results.json" : "results.json"), JSON.stringify(results, null, 2));
    console.log(`브라우저 검증 ${results.length}건 통과`);
  } finally { await browser.close(); }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
