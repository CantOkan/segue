import { expect, test } from "../e2e/segue";
import { heading } from "../e2e/steps";

const FOLDER = "../docs/images";

test("the shelf in the middle of a move", async ({ page, segue }) => {
  await segue.reset({ library: "typical", scene: "running" }); // all of its songs are invented
  await page.setViewportSize({ width: 1280, height: 880 }); // down to a whole board
  for (const colorScheme of ["light", "dark"] as const) {
    // With reduced motion the record lies halfway. Otherwise it would lie at the start.
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    await page.goto("/"); // anew, so that the logo of the other scheme is not still there
    await expect(heading(page)).toHaveText("Today’s songs are moving.");
    await page.evaluate(async () => {
      await document.fonts.ready;
      await Promise.all([...document.images].map((image) => image.decode()));
    });
    await page.screenshot({ path: `${FOLDER}/shelf-${colorScheme}.png`, animations: "disabled" });
  }
});
