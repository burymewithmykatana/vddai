"use strict";

const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { closeSync, existsSync, mkdirSync, mkdtempSync, openSync, readFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { setTimeout: sleep } = require("node:timers/promises");
const { chromium } = require("playwright-core");

const image = {
  name: "tile.png",
  mimeType: "image/png",
  buffer: Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAEUlEQVR4nGNgGAWjYBQwQAEAAxAAAXyL/2UAAAAASUVORK5CYII=",
    "base64",
  ),
};
const admin = { email: "inspection-admin@example.com", password: "disposable-fixture" };
const other = { email: "inspection-owner@example.com", password: "disposable-fixture" };

async function waitForServer(path, child) {
  for (let attempt = 0; attempt < 200; attempt++) {
    if (child.exitCode !== null || child.signalCode !== null) {
      throw new Error("Prediction fixture exited before becoming ready.");
    }
    if (existsSync(path)) {
      const base = readFileSync(path, "utf8");
      assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/);
      const response = await fetch(base + "/demo", { signal: AbortSignal.timeout(1000) }).catch(() => null);
      if (response?.ok) {
        return base;
      }
    }
    await sleep(250);
  }
  throw new Error("Timed out waiting for the prediction fixture.");
}

async function exercise(browser, base, evidence) {
  const context = await browser.newContext({ viewport: { width: 320, height: 820 } });
  try {
    const api = context.request;
    const fixture = async (path) => {
      assert.equal((await api.post(base + "/__fixture/" + path)).status(), 200);
    };
    const signInApi = async (account) => {
      const response = await api.post(base + "/auth/login", { data: account });
      assert.equal(response.status(), 200);
      return { Authorization: "Bearer " + (await response.json()).access_token };
    };
    const registered = await api.post(base + "/auth/register", { data: admin });
    assert.equal(registered.status(), 201);
    const adminId = (await registered.json()).id;
    await fixture("account/" + adminId + "/admin");
    const secondAccount = await api.post(base + "/auth/register", { data: other });
    assert.equal(secondAccount.status(), 201);
    const otherId = (await secondAccount.json()).id;
    const adminHeaders = await signInApi(admin);
    const otherHeaders = await signInApi(other);
    const catalogResponse = await api.get(base + "/models", { headers: adminHeaders });
    assert.equal(catalogResponse.status(), 200);
    const catalog = await catalogResponse.json();
    const firstModel = catalog.models.find(model => model.registry_model_version === catalog.default_registry_version);

    const page = await context.newPage();
    const jsErrors = [];
    page.on("pageerror", error => jsErrors.push(error.message));
    await page.addInitScript(() => {
      const fetchFromApp = window.fetch;
      window.holdNextHistory = false;
      window.holdNextPrediction = false;
      window.fetch = async (path, options) => {
        const response = await fetchFromApp(path, options);
        const isHistory = path.startsWith("/predictions?owner_only=true");
        const holdHistory = isHistory && window.holdNextHistory;
        const holdPrediction = window.holdNextPrediction && /^\/predictions\/\d+$/.test(path);
        if (!holdHistory && !holdPrediction) {
          return response;
        }
        if (holdHistory) {
          window.holdNextHistory = false;
        } else {
          window.holdNextPrediction = false;
        }
        return {
          ok: response.ok,
          status: response.status,
          json: async () => {
            const result = await response.json();
            await new Promise(resolve => {
              if (holdHistory) {
                window.heldHistory = result;
                window.releaseHistory = () => {
                  delete window.releaseHistory;
                  resolve();
                };
              } else {
                window.releasePrediction = resolve;
              }
            });
            return result;
          },
        };
      };
    });
    await page.goto(base + "/demo");
    const email = page.getByLabel("Email", { exact: true });
    const password = page.getByLabel("Password", { exact: true });
    const field = page.getByLabel("Image", { exact: true });
    const model = page.getByRole("combobox", { name: "Model", exact: true });
    const submit = page.getByRole("button", { name: "Submit prediction", exact: true });
    const history = page.locator("#history-list");
    const historyRefresh = page.getByRole("button", { name: "Refresh history" });
    const nextPage = page.getByRole("button", { name: "Next page" });
    const previousPage = page.getByRole("button", { name: "Previous page" });
    const waitText = (id, label) => page.locator(id).getByText(label, { exact: true }).waitFor();
    const signIn = async (account) => {
      await email.fill(account.email);
      await email.press("Tab");
      assert.equal(await password.evaluate(element => document.activeElement === element), true);
      await password.fill(account.password);
      await password.press("Enter");
      await waitText("#catalog-status", "Model catalog loaded.");
    };
    const go = async (expected) => {
      const response = page.waitForResponse(resp => resp.url() === base + "/predictions"
        && resp.request().method() === "POST");
      await submit.press("Enter");
      const received = await response;
      assert.equal(received.status(), expected);
      return received;
    };
    const read = async (id) => {
      const response = await api.get(base + "/predictions/" + id, { headers: adminHeaders });
      assert.equal(response.status(), 200);
      return response.json();
    };
    const row = (id) => history.getByRole("button", { name: new RegExp("^Prediction #" + id + " ·") });
    const verifyResult = async (id) => {
      const result = await read(id);
      for (const [selector, key] of [
        ["#job-label", "predicted_label"], ["#job-score", "anomaly_score"],
        ["#job-threshold", "threshold"], ["#job-package", "model_version"],
      ]) {
        assert.equal(await page.locator(selector).textContent(), String(result[key]));
      }
      return result;
    };

    await signIn(admin);
    assert.equal(await submit.isDisabled(), true);
    assert.equal(await model.inputValue(), firstModel.registry_model_version);
    await field.setInputFiles({ ...image, buffer: Buffer.from("invalid PNG fixture") });
    await go(400);
    await waitText("#upload-status", "Choose a valid image and try again.");
    await field.setInputFiles({ ...image, buffer: Buffer.alloc(1024 * 1024 + 1) });
    await go(413);
    await waitText("#upload-status", "The image exceeds the upload limit. Choose a smaller image.");
    await field.setInputFiles(image);

    await fixture("default/unset");
    await page.getByRole("button", { name: "Refresh catalog" }).click();
    await waitText("#catalog-status", "No default model is configured.");
    assert.equal(await submit.isDisabled(), true);
    const unavailable = await api.post(base + "/predictions", {
      headers: adminHeaders,
      multipart: { image, model_version: firstModel.registry_model_version },
    });
    assert.equal(unavailable.status(), 503);
    await fixture("default/first");
    await page.getByRole("button", { name: "Refresh catalog" }).click();
    await waitText("#catalog-status", "Model catalog loaded.");

    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
    await field.press("Tab");
    assert.equal(await submit.evaluate(element => document.activeElement === element), true);
    await fixture("default/second");
    const updatedCatalog = await api.get(base + "/models", { headers: adminHeaders });
    assert.notEqual((await updatedCatalog.json()).default_registry_version, firstModel.registry_model_version);
    const accepted = await go(202);
    const completedId = (await accepted.json()).prediction_id;
    await waitText("#job-status", "Queued for inspection.");
    await fixture("default/first");
    await fixture("default/second");
    await fixture("worker/start");
    await waitText("#job-status", "Processing image…");

    // Hold the real second-page response across the worker's terminal update.
    await fixture("history/" + adminId);
    await historyRefresh.click();
    await nextPage.waitFor();
    await page.evaluate(() => { window.holdNextHistory = true; });
    await nextPage.press("Enter");
    await page.waitForFunction(() => typeof window.releaseHistory === "function");
    assert.deepEqual(await page.evaluate(() => window.heldHistory.map(({ id, status }) => [id, status])), [
      [completedId, "processing"],
    ]);
    await fixture("worker/finish");
    await waitText("#job-status", "Inspection completed.");
    await page.evaluate(() => window.releaseHistory());
    await history.getByRole("button", { name: "Prediction #" + completedId + " · Completed", exact: true })
      .waitFor({ timeout: 8000 });
    assert.equal(await history.locator("li").count(), 1);
    assert.equal(await previousPage.isEnabled(), true);
    assert.equal(await nextPage.isDisabled(), true);
    console.log("PASS delayed history reconciles the terminal job on the requested page");
    const completed = await verifyResult(completedId);
    assert.equal(completed.model_version, firstModel.package_id);
    assert.equal(completed.model_lineage.package_id, firstModel.package_id);
    await page.screenshot({ path: join(evidence, "result-320.png"), fullPage: true });

    await fixture("review/" + completedId);
    await row(completedId).press("Enter");
    await waitText("#job-status", "Inspection needs review.");
    await verifyResult(completedId);

    await field.setInputFiles(image);
    const failedId = (await (await go(202)).json()).prediction_id;
    await fixture("worker/start?fail=true");
    await fixture("worker/finish");
    await waitText("#job-status", "Inspection failed.");
    assert.equal(await page.locator("#job-result").isVisible(), false);
    assert.equal((await read(failedId)).failure_code, "inference_failed");
    assert.equal(await page.getByText("synthetic fixture failure").count(), 0);

    const otherJob = await api.post(base + "/predictions", { headers: otherHeaders, multipart: { image } });
    assert.equal(otherJob.status(), 202);
    const otherJobId = (await otherJob.json()).prediction_id;
    const historyResponse = page.waitForResponse(resp => resp.url().startsWith(base + "/predictions?")
      && resp.url().includes("owner_only=true"));
    await historyRefresh.click();
    assert.equal((await historyResponse).status(), 200);
    await row(failedId).waitFor();
    assert.equal(await row(otherJobId).count(), 0);
    const unfiltered = await api.get(base + "/predictions", { headers: adminHeaders });
    assert.ok((await unfiltered.json()).some(item => item.id === otherJobId));

    await field.setInputFiles(image);
    await fixture("default/second-only");
    await go(404);
    await waitText("#upload-status", "The selected model is no longer available. Choose a model again.");
    assert.equal(await submit.isDisabled(), true);
    assert.equal(await model.inputValue(), "");
    await model.selectOption({ index: 1 });
    await page.route("**/predictions", route => route.fulfill({
      status: 429,
      headers: { "Retry-After": "15" },
      json: { detail: "internal fixture diagnostic" },
    }), { times: 1 });
    await go(429);
    await waitText("#upload-status", "The prediction request limit was reached. Try again in 15 seconds.");
    assert.equal(await page.getByText("internal fixture diagnostic").count(), 0);

    let attempted = 0;
    await page.route("**/predictions", route => {
      attempted++;
      return route.abort();
    }, { times: 1 });
    await submit.press("Enter");
    await waitText("#upload-status", "The submission could not be confirmed. Check history before submitting again.");
    assert.equal(attempted, 1);

    await nextPage.click();
    await row(completedId).waitFor();
    await page.evaluate(() => { window.holdNextPrediction = true; });
    await row(completedId).press("Enter");
    await page.waitForFunction(() => typeof window.releasePrediction === "function");
    await page.evaluate(() => { window.holdNextHistory = true; });
    await historyRefresh.click();
    await page.waitForFunction(() => typeof window.releaseHistory === "function");
    assert.ok(await page.evaluate(() => window.heldHistory.length > 0));
    await page.getByRole("button", { name: "Sign out" }).press("Enter");
    assert.equal(await field.evaluate(element => element.files.length), 0);
    await signIn(other);
    await row(otherJobId).waitFor();
    await page.evaluate(() => {
      window.releasePrediction();
      window.releaseHistory();
    });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert.equal(await row(completedId).count(), 0);
    assert.equal(await history.locator("li").count(), 1);
    assert.equal(await page.locator("#job-view").isVisible(), false);
    assert.equal(await page.locator("#job-package").textContent(), "");

    await fixture("account/" + otherId + "/inactive");
    await historyRefresh.click();
    await waitText("#sign-in-status", "Your session ended. Sign in again.");
    assert.equal(await history.locator("li").count(), 0);
    assert.deepEqual(jsErrors, []);
    console.log("PASS predictions, polling, pinned results, safe errors, owner history, and session isolation");
  } finally {
    await context.close();
  }
}

async function main() {
  const evidence = mkdtempSync(join(process.env.VDDAI_BROWSER_EVIDENCE_DIR || tmpdir(), "r2-02-browser-"));
  const root = join(evidence, "fixture");
  mkdirSync(root);
  const log = openSync(join(evidence, "fixture.log"), "a");
  const child = spawn(process.env.VDDAI_TEST_PYTHON || "python", [
    "-B", "-m", "app.tests.browser.prediction_demo_fixture", root,
  ], { stdio: ["ignore", log, log], windowsHide: true });
  closeSync(log);
  console.log("Fixture evidence " + evidence);
  let browser;
  let spawnError;
  child.once("error", error => { spawnError = error; });
  try {
    const base = await waitForServer(join(root, "origin.txt"), child);
    browser = await chromium.launch({ executablePath: process.env.VDDAI_BROWSER_EXECUTABLE });
    console.log("Chromium " + browser.version());
    await exercise(browser, base, evidence);
  } catch (error) {
    throw spawnError ?? error;
  } finally {
    if (browser) {
      await browser.close();
    }
    child.kill();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
