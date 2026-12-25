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
        ask(await axeFindings(page), `${what}: axe`).toEqual([]);
      }
    }
    await page.setViewportSize(WIDE);
    await page.emulateMedia({ colorScheme: "light", reducedMotion: "no-preference" });
  });
}

/** Where axe cannot decide, although there is nothing to find. Anything else that it leaves open is a
 * finding. */
const KNOWN = [
  {
    rule: "color-contrast",
    message: "due to a pseudo element",
    // The bar of a song that failed ends 14 px before its title. axe only sees that it is on the
    // same box, and that is enough for it to doubt what a short title stands on.
    element: ".failed .who bdi",
  },
];

/** With all the rules that axe has switched on. */
async function axeFindings(page: Page): Promise<string[]> {
  const { violations, incomplete } = await new AxeBuilder({ page }).analyze();
  const findings = violations.flatMap(described);
  for (const { id, nodes } of incomplete) {
    for (const { target } of nodes) {
      // Something can lie over it, like the bar at the end of a window. Free of that, axe decides.
      const element = page.locator(target.join());
      await element.evaluate((one) => {
        one.scrollIntoView({ block: "center" });
      });
      const again = await new AxeBuilder({ page }).include(target.join()).withRules(id).analyze();
      findings.push(...again.violations.flatMap(described));
      if (again.incomplete.length === 0 && again.passes.length + again.violations.length > 0) {
        continue;
      }
      const text = again.incomplete.flatMap(described).join() || `${id}: ${target.join()}`;
      const isKnown = await element.evaluate(
        (one, reasons) => reasons.some((selector) => one.matches(selector)),
        KNOWN.filter((one) => one.rule === id && text.includes(one.message)).map(
          (one) => one.element,
        ),
      );
      if (!isKnown) findings.push(`undecided, ${text}`);
    }
  }
  await page.evaluate(() => {
    window.scrollTo(0, 0);
  });
  return findings;
}

function described({ id, nodes }: Result): string[] {
  return nodes.map((node) => {
    const reasons = [...node.any, ...node.all, ...node.none].map((one) => one.message);
    return `${id}: ${node.html.slice(0, 200)} ${reasons.join(" ")}`;
  });
}

type Result = Awaited<ReturnType<AxeBuilder["analyze"]>>["violations"][number];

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
