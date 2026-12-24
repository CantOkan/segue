import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { leaveFor } from "../leave";
import {
  aLibrary,
  aMove,
  aReadLibrary,
  fakeApi,
  google,
  refuse,
  spotify,
} from "../test/fakeApi";
import { open } from "../test/open";

vi.mock("../leave");

const SPOTIFY_ADDRESS = "http://127.0.0.1:8321/api/connect/spotify/callback";
const YOUTUBE_ADDRESS = "http://127.0.0.1:8321/api/connect/youtube/callback";
const FAILED =
  "The sign-in didn’t work. Paste the client ID again, and for Google the client secret too, then connect.";
const expired = { ...google, status: "expired" as const };

function server(more: Record<string, unknown> = {}) {
  return fakeApi({
    "GET /migration": aMove(),
    "GET /connections": [],
    "GET /library": aLibrary(),
    ...more,
  });
}

const part = (name: "Spotify" | "Google") => screen.findByRole("region", { name });
const title = () => screen.getByRole("heading", { level: 1 }).textContent;

beforeEach(() => {
  vi.mocked(leaveFor).mockReset();
});

describe("the steps", () => {
  test("Setup shows both redirect addresses with a copy button", async () => {
    server();
    const { user } = open("/setup");
    const write = vi.spyOn(navigator.clipboard, "writeText");
    for (const [name, address] of [
      ["Spotify", SPOTIFY_ADDRESS],
      ["Google", YOUTUBE_ADDRESS],
    ] as const) {
      const section = within(await part(name));
      expect(section.getByText(address)).toBeVisible();
      await user.click(section.getByRole("button", { name: /^Copy/ }));
      expect(write).toHaveBeenLastCalledWith(address);
      expect(section.getByRole("button", { name: /^Copied/ })).toBeVisible();
      expect(section.getByRole("status")).toHaveTextContent("Address copied");
    }
    await waitFor(
      () => {
        expect(screen.queryByRole("button", { name: /^Copied/ })).not.toBeInTheDocument();
      },
      { timeout: 3000 },
    );
  });

  test("a browser that does not let pages copy gets the address selected instead", async () => {
    server();
    const { user } = open("/setup");
    const section = within(await part("Spotify"));
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("not allowed"));
    await user.click(section.getByRole("button", { name: /^Copy/ }));
    await waitFor(() => {
      expect(window.getSelection()?.toString()).toBe(SPOTIFY_ADDRESS);
    });
    expect(section.queryByRole("button", { name: /^Copied/ })).not.toBeInTheDocument();
  });

  test("Setup says to keep Spotify Premium and which Google account to use", async () => {
    server();
    open("/setup");
    expect(await part("Spotify")).toHaveTextContent(
      "Keep Spotify Premium until the final check is done.",
    );
    expect(await part("Google")).toHaveTextContent(
      "Sign in with the Google account that created the project. Other accounts won’t work.",
    );
  });

  test("the YouTube API must be enabled, and the pages open next to this one", async () => {
    server();
    open("/setup");
    const google = within(await part("Google"));
    const link = google.getByRole("link", { name: /^YouTube Data API v3/ });
    expect(link).toHaveAttribute(
      "href",
      "https://console.cloud.google.com/apis/library/youtube.googleapis.com",
    );
    for (const one of within(screen.getByRole("main")).getAllByRole("link")) {
      expect(one).toHaveAttribute("target", "_blank");
      expect(one).toHaveAccessibleName(/opens in a new tab/);
    }
  });
});

describe("connecting", () => {
  test("Spotify needs the client ID only", async () => {
    const { asked } = server({ "POST /connect/spotify": { open: "https://accounts.example/a" } });
    const { user } = open("/setup");
    const section = within(await part("Spotify"));
    expect(section.queryByLabelText("Client secret")).not.toBeInTheDocument();
    await user.type(section.getByLabelText("Client ID"), " abc ");
    await user.click(section.getByRole("button", { name: "Connect Spotify" }));
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalledWith("https://accounts.example/a");
    });
    expect(asked.at(-1)).toEqual({ route: "POST /connect/spotify", body: { client_id: "abc" } });
  });

  test("Google needs both keys, and the browser keeps neither", async () => {
    const { asked } = server({ "POST /connect/youtube": { open: "https://google.example/a" } });
    const { user, queries } = open("/setup");
    const section = within(await part("Google"));
    const id = section.getByLabelText("Client ID");
    const secret = section.getByLabelText("Client secret");
    expect(secret).toHaveAttribute("type", "password");
    for (const field of [id, secret]) {
      expect(field).toHaveAttribute("autocomplete", "off");
      expect(field).toHaveAttribute("spellcheck", "false");
    }
    await user.type(id, "my-id");
    await user.type(secret, "my-secret{Enter}");
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalledWith("https://google.example/a");
    });
    expect(asked.at(-1)?.body).toEqual({ client_id: "my-id", client_secret: "my-secret" });
    expect(secret).toHaveValue("");
    const kept = JSON.stringify([
      queries.getQueryCache().getAll(),
      queries.getMutationCache().getAll(),
      Object.entries(localStorage),
      Object.entries(sessionStorage),
    ]);
    expect(kept).not.toMatch(/my-id|my-secret/);
  });

  test("the secret can be shown", async () => {
    server();
    const { user } = open("/setup");
    const section = within(await part("Google"));
    const show = section.getByRole("button", { name: "Show client secret" });
    await user.click(show);
    expect(section.getByLabelText("Client secret")).toHaveAttribute("type", "text");
    await user.click(section.getByRole("button", { name: "Hide client secret" }));
    expect(section.getByLabelText("Client secret")).toHaveAttribute("type", "password");
  });

  test("an empty field says what is missing and gets the focus", async () => {
    const { asked } = server();
    const { user } = open("/setup");
    const section = within(await part("Google"));
    const connect = section.getByRole("button", { name: "Connect Google" });
    await user.click(connect);
    const id = section.getByLabelText("Client ID");
    expect(id).toHaveFocus();
    expect(id).toBeInvalid();
    expect(id).toHaveAccessibleDescription(/Paste the client ID first\./);
    await user.type(id, "my-id");
    expect(id).toBeValid();
    await user.click(connect);
    const secret = section.getByLabelText("Client secret");
    expect(secret).toHaveFocus();
    expect(secret).toHaveAccessibleDescription(/^Paste the client secret first\./);
    expect(asked.filter((one) => one.route.startsWith("POST"))).toEqual([]);
  });

  test("a refusal is shown as it is, and trying again is possible", async () => {
    server({ "POST /connect/spotify": refuse(409, "This move is finished.") });
    const { user } = open("/setup");
    const section = within(await part("Spotify"));
    await user.type(section.getByLabelText("Client ID"), "abc{Enter}");
    expect(await section.findByRole("alert")).toHaveTextContent("This move is finished.");
    expect(leaveFor).not.toHaveBeenCalled();
    expect(section.getByRole("button", { name: "Connect Spotify" })).toBeEnabled();
  });

  test("coming back with the Back button finds a button that works", async () => {
    server({ "POST /connect/spotify": { open: "https://accounts.example/a" } });
    const { user } = open("/setup");
    const section = within(await part("Spotify"));
    await user.type(section.getByLabelText("Client ID"), "abc{Enter}");
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalled();
    });
    expect(section.getByRole("button", { name: "Connect Spotify" })).toBeEnabled();
  });
});

describe("after a sign-in", () => {
  test("a connected service takes one line", async () => {
    server({ "GET /connections": [spotify] });
    open("/setup");
    const section = await part("Spotify");
    expect(section).toHaveTextContent("Spotify is connected as Jane Doe.");
    expect(within(section).queryByLabelText("Client ID")).not.toBeInTheDocument();
    expect(title()).toBe("Now connect Google");
    expect(within(await part("Google")).getByLabelText("Client ID")).toBeVisible();
  });

  test("signing in again asks for the keys only", async () => {
    server({ "GET /connections": [spotify, google] });
    const { user } = open("/setup");
    const section = within(await part("Google"));
    const again = section.getByRole("button", { name: /^Sign in again/ });
    expect(again).toHaveAttribute("aria-expanded", "false");
    await user.click(again);
    expect(again).toHaveAttribute("aria-expanded", "true");
    expect(section.getByLabelText("Client secret")).toBeVisible();
    expect(section.queryByText(YOUTUBE_ADDRESS)).not.toBeInTheDocument();
    await user.click(section.getByRole("button", { name: "Show all steps" }));
    expect(section.getByText(YOUTUBE_ADDRESS)).toBeVisible();
  });

  test("an expired sign-in says so, and asks for the keys at once", async () => {
    server({ "GET /connections": [spotify, expired] });
    open("/setup");
    const section = await part("Google");
    expect(within(section).getByRole("button", { name: "Connect Google" })).toBeVisible();
    expect(section).toHaveTextContent("Sign in to Google again to continue.");
    expect(title()).toBe("Access to Google has ended");
    expect(screen.queryByRole("button", { name: /library/ })).not.toBeInTheDocument();
  });

  test("only a service that was connected before has to be signed in to again", async () => {
    server({ "GET /connections": [{ ...spotify, status: "expired" }] });
    open("/setup");
    const fresh = await part("Google");
    expect(title()).toBe("Access to Spotify has ended");
    expect(fresh).toHaveTextContent(YOUTUBE_ADDRESS);
  });

  test("both sign-ins can have ended", async () => {
    server({ "GET /connections": [expired, { ...spotify, status: "expired" }] });
    open("/setup");
    await part("Google");
    expect(title()).toBe("Access to Spotify and Google has ended");
  });

  test("the page says what went wrong when it cannot ask the server", async () => {
    server({ "GET /connections": refuse(500, "Something went wrong inside Segue.") });
    open("/setup");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Something went wrong inside Segue.",
    );
  });
});

describe("a sign-in that failed", () => {
  test("Setup explains a missing YouTube channel", async () => {
    server({ "GET /connections": [spotify] });
    open("/setup?problem=no_channel");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "This Google account has no YouTube channel. Open YouTube, create one, then connect again.",
    );
    expect(window.location.href).toBe("http://127.0.0.1:8321/setup");
    expect(await part("Google")).toBeVisible();
    expect(alert).toBeVisible(); // still, after the code has left the address
  });

  test.each([
    [
      "api_off",
      "YouTube Data API v3 isn’t enabled in your Google project. Enable it, wait a minute, then connect again.",
    ],
    [
      "other_account",
      "You signed in with a different account than before, and a move can’t change accounts halfway. Connect again with the account it started with.",
    ],
    ["expired_link", "The sign-in took too long, or Segue was restarted meanwhile. Connect again."],
    ["denied", "You didn’t give permission, so nothing was connected. Connect again and allow access."],
    ["failed", FAILED],
    ["constructor", FAILED], // not a code
  ])("%s", async (code, text) => {
    server();
    open(`/setup?problem=${encodeURIComponent(code)}`);
    expect((await screen.findByRole("alert")).textContent).toBe(text);
    expect(window.location.search).toBe("");
  });

  test("without a code there is no message", async () => {
    server();
    open("/setup");
    await part("Google");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("reading the library", () => {
  const read = () => screen.findByRole("button", { name: "Read my Spotify library" });

  test("shows what the server does, and goes on when it is done", async () => {
    const { routes } = server({
      "GET /connections": [spotify, google],
      "POST /library/read": () => {
        routes["GET /library"] = aLibrary({ reading: "Reading liked songs: 50 of 1,000" });
        return Response.json({ reading: true }, { status: 202 });
      },
    });
    const { user } = open("/setup");
    await user.click(await read());
    expect(await screen.findByText("Reading liked songs: 50 of 1,000")).toBeVisible();
    expect(title()).toBe("Reading your Spotify library");
    routes["GET /library"] = aReadLibrary();
    await waitFor(
      () => {
        expect(window.location.pathname).toBe("/choose");
      },
      { timeout: 3000 },
    );
  });

  test("a read that is over before anyone looks goes on, too", async () => {
    const { routes } = server({
      "GET /connections": [spotify, google],
      "POST /library/read": () => {
        routes["GET /library"] = aReadLibrary();
        return Response.json({ reading: true }, { status: 202 });
      },
    });
    const { user } = open("/setup");
    await user.click(await read());
    await waitFor(() => {
      expect(window.location.pathname).toBe("/choose");
    });
  });

  test("a read that failed says why and can be tried again", async () => {
    server({
      "GET /connections": [spotify, google],
      "GET /library": aLibrary({ problem: "Spotify is busy right now." }),
    });
    open("/setup");
    expect(await screen.findByRole("alert")).toHaveTextContent("Spotify is busy right now.");
    expect(await read()).toBeEnabled();
  });

  test("a refusal to read is shown", async () => {
    server({
      "GET /connections": [spotify, google],
      "POST /library/read": refuse(409, "The library cannot be read again."),
    });
    const { user } = open("/setup");
    await user.click(await read());
    expect(await screen.findByRole("alert")).toHaveTextContent("The library cannot be read again.");
    expect(await read()).toBeEnabled();
  });

  test("a library that is read already leads to the choice", async () => {
    server({ "GET /connections": [spotify, google], "GET /library": aReadLibrary() });
    const { user } = open("/setup");
    await user.click(await screen.findByRole("link", { name: "Choose what to move" }));
    expect(window.location.pathname).toBe("/choose");
  });

  test("while YouTube is asked for its playlists, the page says so", async () => {
    server({
      "GET /connections": [spotify, google],
      "GET /library": () => new Promise(() => undefined),
    });
    open("/setup");
    expect(await screen.findByText("Reading your YouTube playlists.")).toBeVisible();
    expect(title()).toBe("Both accounts are connected");
  });

  test("after signing in again during a move, the way back is there", async () => {
    const { asked } = server({
      "GET /migration": aMove({ state: "paused", pause_reason: "signed_out", test_passed: true }),
      "GET /migration/shelf": { boards: [], moved: 0, total: 0 },
      "GET /connections": [spotify, google],
    });
    const { user } = open("/setup");
    await user.click(await screen.findByRole("link", { name: "Back to the move" }));
    expect(window.location.pathname).toBe("/");
    expect(asked.map((one) => one.route)).not.toContain("GET /library");
  });
});
