import { expect, test, vi } from "vitest";
import { fakeApi, refuse } from "../test/fakeApi";
import { ApiError, api } from "./client";

test("a refusal carries the server’s own sentence", async () => {
  fakeApi({ "POST /library/read": refuse(409, "This move is finished.") });
  await expect(api.readLibrary()).rejects.toThrow(new ApiError("This move is finished.", true));
});

test("a refusal that ends with YouTube’s day says when in the time of this computer", async () => {
  vi.spyOn(navigator, "language", "get").mockReturnValue("en-GB");
  const startsAgain = new Date(2026, 11, 25, 11, 5).toISOString();
  const answer = { detail: "Today’s allowance is used up.", starts_again_at: startsAgain };
  fakeApi({ "POST /plan": Response.json(answer, { status: 503 }) });
  await expect(api.plan({ lists: [], first: [], country: null })).rejects.toThrow(
    new ApiError("Today’s allowance is used up. It starts again at 11:05.", true),
  );
});

test("no answer at all says that Segue isn’t running", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  await expect(api.move()).rejects.toThrow(
    new ApiError("Segue isn’t running. Start it again, then reload this page.", false),
  );
});

test.each([
  ["an error page", new Response("Bad gateway", { status: 502 })],
  ["an error with another shape", Response.json({ detail: [{ msg: "x" }] }, { status: 422 })],
  ["something that is not JSON", new Response("<!doctype html>")],
])("%s gets a sentence of ours", async (_, answer) => {
  fakeApi({ "GET /migration": answer });
  await expect(api.move()).rejects.toThrow(
    new ApiError(
      "Segue gave an answer this page can’t read. Reload the page and try again.",
      true,
    ),
  );
});

test("keys go to the server as JSON", async () => {
  const { asked } = fakeApi({ "POST /connect/spotify": { open: "https://accounts.example" } });
  const answer = await api.connect("spotify", { client_id: "abc" });
  expect(answer.open).toBe("https://accounts.example");
  expect(asked).toEqual([{ route: "POST /connect/spotify", body: { client_id: "abc" } }]);
});
