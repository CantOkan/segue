// What every screen has to be, whatever it shows.

import AxeBuilder from "@axe-core/playwright";
import { type Page, test } from "@playwright/test";
import { expect } from "./segue";

const WIDE = { width: 1280, height: 800 };
const PHONE = { width: 360, height: 740 };

/** Leaves the page as it was, so that a test can go on from there. */
export async function checkLooks(page: Page, screen: string): Promise<void> {
  await test.step(`looks: ${screen}`, async () => {
    const ask = expect.configure({ soft: true }); // so that one run tells about all of them
    await page.emulateMedia({ reducedMotion: "reduce" });
    ask(await whatMoves(page), `${screen}: moves in spite of reduced motion`).toEqual([]);
    for (const [size, viewport] of Object.entries({ wide: WIDE, phone: PHONE })) {
      await page.setViewportSize(viewport);
      ask(await whatScrolls(page), `${screen}, ${size}: scrolls sideways`).toEqual([]);
      for (const colorScheme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme });
        const what = `${screen}, ${size}, ${colorScheme}`;
        ask(await axeViolations(page), `${what}: axe`).toEqual([]);
      }
    }
    await page.setViewportSize(WIDE);
    await page.emulateMedia({ colorScheme: "light", reducedMotion: "no-preference" });
  });
}

/** With all the rules that axe has switched on. */
async function axeViolations(page: Page): Promise<string[]> {
  const { violations } = await new AxeBuilder({ page }).analyze();
  return violations.flatMap(({ id, nodes }) =>
    nodes.map((node) => `${id}: ${node.html.slice(0, 200)} ${node.failureSummary ?? ""}`),
  );
}

/** The page itself, or a part of it. */
function whatScrolls(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const canScroll = (element: Element) =>
      element === document.scrollingElement ||
      ["auto", "scroll"].includes(getComputedStyle(element).overflowX);
    return [...document.querySelectorAll("*")]
      .filter((element) => canScroll(element) && element.scrollWidth > element.clientWidth)
      .map((element) => `${element.outerHTML.slice(0, 120)} by ${element.scrollWidth}px`);
  });
}

/** Every element that has an animation, or would have a transition with its next change. */
export function whatMoves(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const lasts = (times: string) => times.split(", ").some((time) => Number.parseFloat(time) > 0);
    const moves = (style: CSSStyleDeclaration) =>
      lasts(style.transitionDuration) ||
      (style.animationName !== "none" && lasts(style.animationDuration)) ||
      style.scrollBehavior === "smooth";
    const elements = [...document.querySelectorAll("*")]
      .filter((element) =>
        [undefined, "::before", "::after"].some((part) => moves(getComputedStyle(element, part))),
      )
      .map((element) => element.outerHTML.slice(0, 120));
    return [...elements, ...document.getAnimations().map((one) => `animation ${one.id}`)];
  });
}
