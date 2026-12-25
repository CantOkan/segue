import { type Locator, type Page, expect } from "@playwright/test";

const LONGEST_WAY = 80; // more than any screen of these tests has

/** Goes on with the Tab key until this has the focus, and somebody can see that it has. */
export async function tabTo(page: Page, target: Locator): Promise<void> {
  await expect(target).toBeVisible();
  for (let step = 0; step < LONGEST_WAY; step += 1) {
    await page.keyboard.press("Tab");
    if (await target.evaluate((element) => element === document.activeElement)) {
      await expect.poll(() => whatHidesFocus(target)).toBeUndefined();
      return;
    }
  }
  throw new Error(`The Tab key does not lead to ${target.toString()}`);
}

/** The same, and then presses it. */
export async function tabAndPress(page: Page, target: Locator): Promise<void> {
  await tabTo(page, target);
  await page.keyboard.press("Enter");
}

export async function tabAndType(page: Page, target: Locator, text: string): Promise<void> {
  await tabTo(page, target);
  await page.keyboard.type(text);
}

/** Why nobody sees where the focus is. */
function whatHidesFocus(target: Locator): Promise<string | undefined> {
  return target.evaluate((element) => {
    const isDrawn = [undefined, "::before", "::after"].some((part) => {
      const { outlineStyle, outlineWidth } = getComputedStyle(element, part);
      return outlineStyle !== "none" && Number.parseFloat(outlineWidth) >= 2;
    });
    if (!isDrawn) return "it has no outline";
    const { left, top, width, height } = element.getBoundingClientRect();
    const there = document.elementFromPoint(left + width / 2, top + height / 2);
    if (there === null) return "it is outside the window";
    const isOnTop = element.contains(there) || there.contains(element);
    return isOnTop ? undefined : `it is behind ${there.outerHTML.slice(0, 80)}`;
  });
}
