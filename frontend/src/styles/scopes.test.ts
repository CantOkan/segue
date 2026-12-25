import { readFileSync } from "node:fs";
import { expect, test } from "vitest";

/** All style sheets end up in one, so a rule for `.failed` alone would hit the shelf too. */
function selectorsOf(sheet: string): string[] {
  return readFileSync(sheet, "utf8")
    .replaceAll(/\/\*[^]*?\*\//g, "")
    .replaceAll(/@media[^{]*\{/g, "")
    .split("}")
    .flatMap((rule) => rule.split("{")[0]?.split(/,(?![^(]*\))/) ?? [])
    .map((selector) => selector.trim())
    .filter(Boolean);
}

test.each([
  ["needs", ".needs-you"],
  ["by-hand", ".by-hand"],
  ["finished", ".finished"],
  ["end", ".end"],
  ["settings", ".settings"],
])("every rule for the screen %s is under %s", (screen, scope) => {
  const selectors = selectorsOf(`src/screens/${screen}/${screen}.css`);
  expect(selectors.length).toBeGreaterThan(3);
  const isScoped = new RegExp(`(^|\\s)\\${scope}(?![\\w-])`);
  expect(selectors.filter((selector) => !isScoped.test(selector))).toEqual([]);
});
