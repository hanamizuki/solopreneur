const assert = require("node:assert/strict");
const { mkdtemp, readFile, rm, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const { test } = require("node:test");
const { pathToFileURL } = require("node:url");
const { chromium, webkit } = require("playwright");

const templatePath = resolve(__dirname, "../../skills/designer/palette/assets/palette.html");

for (const engine of [chromium, webkit]) {
  test(engine.name() + " edits and exports a local palette", async () => {
    const browser = await engine.launch();
    const folder = await mkdtemp(join(tmpdir(), "palette-test-"));
    try {
      const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
      await page.route(/^https?:/, route => route.abort());
      const errors = [];
      page.on("pageerror", error => errors.push(error.message));
      page.on("console", message => {
        if (message.type() === "error") errors.push(message.text());
      });
      await page.goto(pathToFileURL(templatePath).href);
      const paper = page.getByLabel("Paper", { exact: true });
      const text = page.getByLabel("Text", { exact: true });
      const preview = page.locator("#palette-preview");
      const color = name => preview.evaluate((element, key) => element.style.getPropertyValue(key), name);
      const compare = page.getByRole("button", { name: "View original" });
      const json = page.getByRole("button", { name: "Download JSON" });
      const css = page.getByRole("button", { name: "Download CSS" });
      await page.getByLabel("Starting palette").selectOption({ label: "Blue print" });
      await paper.fill("#FFFFFF");
      await text.fill("rgba(255, 255, 255, .5)");
      assert.match(await page.locator("#checks li").first().innerText(), /1\.00:1.*Below 4\.5:1/);
      assert.equal(await page.getByLabel("Pick color for Text", { exact: true }).isVisible(), false);
      await text.fill("var(--unresolved)");
      assert.equal(await text.getAttribute("aria-invalid"), "true");
      assert.equal(await json.isDisabled(), true);
      assert.equal(await color("--ink"), "rgba(255, 255, 255, .5)");
      await text.fill("red /*");
      assert.equal(await text.getAttribute("aria-invalid"), "true");
      assert.equal(await css.isDisabled(), true);
      assert.equal(await color("--ink"), "rgba(255, 255, 255, .5)");
      await text.fill("#000000");
      assert.match(await page.locator("#checks li").first().innerText(), /21\.00:1.*Meets/);
      await compare.focus();
      await page.keyboard.press("Enter");
      assert.equal(await paper.isDisabled(), true);
      assert.equal(await color("--paper"), "#F4F0E8");
      const [draft] = await Promise.all([page.waitForEvent("download"), json.click()]);
      assert.equal(draft.suggestedFilename(), "palette.json");
      assert.deepEqual(JSON.parse(await readFile(await draft.path(), "utf8"))[0], {
        name: "--paper", original: "#F4F0E8", value: "#FFFFFF",
      });
      await compare.click();
      const [variables] = await Promise.all([page.waitForEvent("download"), css.click()]);
      assert.match(await readFile(await variables.path(), "utf8"), /^:root \{\n  --paper: #FFFFFF;/);
      await page.getByRole("button", { name: "Reset draft" }).click();
      assert.equal(await color("--paper"), "#E9EFF4");
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
      assert.deepEqual(errors, []);

      const template = await readFile(templatePath, "utf8");
      const sourceName = '[data-theme="light"] --paper';
      const named = template.replaceAll('"--paper"', JSON.stringify(sourceName)).replace(
        '"label": "Paper"',
        '"label": "Paper \\u003c/script>", "property": "--paper"',
      );
      const namedPath = join(folder, "named-colors.html");
      await writeFile(namedPath, named);
      await page.goto(pathToFileURL(namedPath).href);
      assert.equal(await css.isVisible(), false);
      await page.getByLabel("Paper </script>", { exact: true }).fill("#123456");
      assert.equal(await color("--paper"), "#123456");
      assert.deepEqual(errors, []);
    } finally {
      await browser.close();
      await rm(folder, { recursive: true, force: true });
    }
  });
}
