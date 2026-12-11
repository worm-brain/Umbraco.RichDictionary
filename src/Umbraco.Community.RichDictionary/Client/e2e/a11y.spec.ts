// axe reports no serious or critical accessibility issues on a dictionary item open in the
// package's editor, in each editor mode.
import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import {
  ENGLISH,
  createItem,
  deleteItem,
  markdownLines,
  openItem,
  richTextField,
  uniqueName,
  useEditorMode,
} from "./support/dictionary.js";
import { expect, test } from "./support/test.js";

/** The impacts that fail the check; minor and moderate findings are not enforced. */
const FAILING_IMPACTS = new Set(["serious", "critical"]);

/**
 * Findings in backoffice chrome the package does not render, as an axe rule id and a shadow-host
 * element the offending node sits under. `AxeBuilder.exclude` cannot reach these nodes through
 * the nested shadow roots, so they are dropped from the results instead.
 */
const BACKOFFICE_FINDINGS: ReadonlyArray<{ rule: string; under: string }> = [
  // axe 4.14 reports the core section tree's `uui-menu-item` (Umbraco's dictionary tree in the
  // sidebar): its accessible name does not contain its visible text. Not part of this package.
  { rule: "label-content-name-mismatch", under: "umb-default-tree-item" },
];

/** Whether an axe node is a known backoffice finding from `BACKOFFICE_FINDINGS`. */
function isBackofficeFinding(rule: string, target: unknown): boolean {
  const path = JSON.stringify(target);
  return BACKOFFICE_FINDINGS.some((finding) => finding.rule === rule && path.includes(`"${finding.under}"`));
}

/**
 * Runs axe on the page and returns its serious and critical violations, one line per rule with
 * the offending targets, so a failure reads as a list.
 *
 * The whole page is scanned, backoffice chrome included, because `AxeBuilder.include` cannot
 * select inside the backoffice's nested shadow roots. Add any exclusion as a narrow entry in
 * `BACKOFFICE_FINDINGS` with the reason beside it.
 */
async function seriousViolations(page: Page): Promise<Array<string>> {
  const results = await new AxeBuilder({ page }).analyze();
  return results.violations
    .filter((violation) => FAILING_IMPACTS.has(violation.impact ?? ""))
    .map((violation) => ({
      ...violation,
      nodes: violation.nodes.filter((node) => !isBackofficeFinding(violation.id, node.target)),
    }))
    .filter((violation) => violation.nodes.length > 0)
    .map(
      (violation) =>
        `${violation.impact} ${violation.id}: ${violation.help} -> ${violation.nodes
          .map((node) => JSON.stringify(node.target))
          .join(", ")}`,
    );
}

let created = "";

test.afterEach(async ({ page }) => {
  await deleteItem(page, created);
});

test("Rte mode: the open item has no serious accessibility issues", async ({ page }) => {
  created = await createItem(page, uniqueName("A11yRte"), {
    [ENGLISH.isoCode]: "<p><strong>Free</strong> delivery</p>",
  });

  await openItem(page, created);
  await expect(richTextField(page).locator("strong")).toHaveText("Free");

  expect(await seriousViolations(page)).toEqual([]);
});

test("Markdown mode: the open item has no serious accessibility issues", async ({ page }) => {
  await useEditorMode(page, "Markdown");
  created = await createItem(page, uniqueName("A11yMarkdown"), { [ENGLISH.isoCode]: "**Free** delivery" });

  await openItem(page, created);
  await expect(markdownLines(page)).toHaveText("**Free** delivery");

  expect(await seriousViolations(page)).toEqual([]);
});
