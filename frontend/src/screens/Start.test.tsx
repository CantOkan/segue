import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import type { Library } from "../api/client";
import * as copy from "../copy/limits";
import {
  CHANGED,
  aMove,
  aPlan,
  aPlaylist,
  aReadLibrary,
  aShelf,
  aSongTest,
  fakeApi,
  google,
  likes,
  limits,
  onlyWith,
  refuse,
  spotify,
} from "../test/fakeApi";
import { open } from "../test/open";

const ready = aMove({ state: "ready", test_passed: true, account_name: "Jane Doe" });
const plan = aPlan({ songs: 1200, likes: 995, new_playlists: 10, existing_playlists: 2 });
const saved: Library = {
  ...aReadLibrary(
    aPlaylist(2, "Road trip", { selected: true, mode: "append", same_name: true }),
    aPlaylist(3, "Not this one"),
    aPlaylist(4, "Gym", { selected: true }),
  ),
  chosen: true,
  first: [4],
  country: "TR",
};
saved.lists[0] = { ...likes, selected: true };

function server(more: Record<string, unknown> = {}) {
  return fakeApi({
    "GET /migration": ready,
    "GET /connections": [spotify, google],
    "GET /library": saved,
    "GET /limits": limits,
    "GET /by-hand": [],
    "GET /migration/test": aSongTest(0),
    "GET /migration/shelf": aShelf(["moved", "moved", "moved", "moved", "moved", "waiting"]),
    "POST /plan": plan,
    ...more,
  });
}

const consent = (name: string) => screen.findByRole("button", { name });
const EVERYTHING =
  "Like 995 songs, create 10 playlists and add songs to 2 existing ones on Jane Doe";

test("start button names the action and the account", async () => {
  const { routes, asked } = server();
  const { user } = open("/start");
  const button = await consent(EVERYTHING);
  const running = { ...ready, state: "running" as const };
  routes["POST /migration/start"] = () => {
    routes["GET /migration"] = running;
    return running;
  };
  await user.click(button);
  await waitFor(() => {
    expect(window.location.pathname).toBe("/");
  });
  expect(asked.filter((one) => one.route === "POST /migration/start")).toHaveLength(1);
});

test("the numbers come from the choice that the server has saved", async () => {
  const { asked } = server();
  open("/start");
  await consent(EVERYTHING);
  expect(asked.find((one) => one.route === "POST /plan")?.body).toEqual({
    lists: [
      { id: 1, mode: "new" },
      { id: 2, mode: "append" },
      { id: 4, mode: "new" },
    ],
    first: [4],
    country: "TR",
  });
});

test("start screen shows length, daily writes, open once a day, shared likes, changes during the move, no bulk undo", async () => {
  server();
  open("/start");
  await consent(EVERYTHING);
  const main = screen.getByRole("main");
  for (const text of [
    copy.length(12, 100, 84),
    copy.dailyWrites(196),
    copy.openOnceADay,
    copy.sharedLikes,
    copy.changesDuringTheMove,
    copy.noBulkUndo(5),
  ]) {
    expect(main).toHaveTextContent(text);
  }
  expect(within(main).getAllByRole("listitem")).toHaveLength(5);
});

test("parts with zero are left out of the button", async () => {
  server({ "POST /plan": aPlan({ likes: 995 }) });
  open("/start");
  expect(await consent("Like 995 songs on Jane Doe")).toBeVisible();
});

test("what does not apply is left out", async () => {
  server({ "POST /plan": aPlan({ days: 1, likes: 0, new_playlists: 3 }) });
  open("/start");
  await consent("Create 3 playlists on Jane Doe");
  const main = screen.getByRole("main");
  expect(main).toHaveTextContent("This will take one day.");
  expect(main).not.toHaveTextContent("Likes are shared");
  expect(main).not.toHaveTextContent("once a day");
  expect(main).not.toHaveTextContent("196");
});

test("when the writes are the limit, they are named once", async () => {
  server({ "POST /plan": aPlan({ limited_by: "writes" }) });
  open("/start");
  await consent("Like 1,000 songs on Jane Doe");
  expect(screen.getByRole("main").textContent.match(/196/g)).toHaveLength(1);
});

test("the choice can still be changed", async () => {
  server();
  open("/start");
  await consent(EVERYTHING);
  expect(screen.getByRole("link", { name: "Change what to move" })).toHaveAttribute(
    "href",
    "/choose",
  );
});

test("with nothing left to add, only the final check follows", async () => {
  server({ "POST /plan": aPlan({ days: 0, songs: 0, likes: 0 }) });
  open("/start");
  expect(await consent("Start the final check")).toBeVisible();
  expect(screen.getByRole("main")).not.toHaveTextContent("on Jane Doe");
});

test("the number of test songs is the real one", async () => {
  server({ "GET /migration/shelf": aShelf(["moved", "review", "waiting"]) });
  open("/start");
  await consent(EVERYTHING);
  expect(screen.getByRole("main")).toHaveTextContent(
    "Segue can’t undo this in one go. Check your test song before you continue.",
  );
});

test.each([
  ["nothing is ticked", { ...saved, lists: [{ ...likes, selected: false }] }],
  ["only an empty playlist is ticked", saved],
])("if %s, the page says so and leads back to the choice", async (_, library) => {
  server({
    "GET /library": library,
    "GET /migration/shelf": aShelf(),
    "POST /plan": aPlan({ days: 0, songs: 0, likes: 0 }),
  });
  open("/start");
  expect(await screen.findByRole("link", { name: "Choose what to move" })).toHaveAttribute(
    "href",
    "/choose",
  );
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Nothing is chosen yet");
  expect(screen.getByRole("main")).not.toHaveTextContent("done");
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

test("a refusal stands above the button", async () => {
  server({ "POST /migration/start": refuse(409, "The move is paused. Resume it instead.") });
  const { user } = open("/start");
  await user.click(await consent(EVERYTHING));
  expect(await screen.findByRole("alert")).toHaveTextContent("The move is paused.");
  expect(await consent(EVERYTHING)).toBeEnabled();
});

test("what another window has chosen is shown before anything starts", async () => {
  const { asked, routes } = server();
  const { user } = open("/start");
  const button = await consent(EVERYTHING);
  const other = { ...saved, lists: [{ ...likes, selected: false }, ...saved.lists.slice(1)] };
  routes["GET /library"] = other;
  routes["POST /plan"] = aPlan({ songs: 104, likes: 0, new_playlists: 2, version: "plan-2" });
  routes["POST /migration/start"] = onlyWith("plan-2", { ...ready, state: "running" });
  await user.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent(CHANGED);
  // Together with the sentence, not after it.
  await user.click(screen.getByRole("button", { name: "Create 2 playlists on Jane Doe" }));
  await waitFor(() => {
    expect(window.location.pathname).toBe("/");
  });
  const sent = (route: string) => asked.filter((one) => one.route === route);
  expect(sent("POST /migration/start").map((one) => one.body)).toEqual([
    { version: "plan-1" },
    { version: "plan-2" },
  ]);
  // The other choice is described, not taken back.
  expect(sent("POST /plan").at(-1)?.body).toMatchObject({ lists: [{ id: 2 }, { id: 4 }] });
});

test("an ended access is asked for before the consent", async () => {
  server({ "GET /connections": [spotify, { ...google, status: "expired" }] });
  open("/start");
  expect(await screen.findByRole("link", { name: "Sign in to Google again" })).toBeVisible();
  expect(screen.queryByRole("button", { name: EVERYTHING })).not.toBeInTheDocument();
});

test("without a plan there is no consent to give", async () => {
  server({ "POST /plan": refuse(503, "YouTube did not respond.") });
  open("/start");
  expect(await screen.findByRole("alert")).toHaveTextContent("YouTube did not respond.");
  expect(screen.queryByRole("button", { name: /Jane Doe/ })).not.toBeInTheDocument();
});

test("before the test has passed it leads away", async () => {
  server({ "GET /migration": aMove({ account_name: "Jane Doe" }) });
  open("/start");
  await waitFor(() => {
    expect(window.location.pathname).toBe("/choose");
  });
});
