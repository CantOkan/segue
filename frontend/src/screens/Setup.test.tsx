import { act, screen, waitFor, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { leaveFor } from "../leave";
import {
  FakeEventSource,
  aLibrary,
  aMove,
  aReadLibrary,
  fakeApi,
  google,
  noGoogle,
  noSpotify,
  refuse,
  spotify,
} from "../test/fakeApi";
import { open } from "../test/open";

vi.mock("../leave");

const SPOTIFY_ADDRESS = "http://127.0.0.1:8321/api/connect/spotify/callback";
const YOUTUBE_ADDRESS = "http://127.0.0.1:8321/api/connect/youtube/callback";
const FAILED =
  "The sign-in didn’t work. Connect again. If it fails once more, a key may be wrong: then choose “Use other keys”.";
const expired = { ...google, status: "expired" as const };
/** After an attempt that did not work. */
const triedGoogle = { ...noGoogle, has_keys: true };

function server(more: Record<string, unknown> = {}) {
  return fakeApi({
    "GET /migration": aMove(),
    "GET /connections": [noSpotify, noGoogle],
    "GET /library": aLibrary(),
    ...more,
  });
}

const part = (name: "Spotify" | "Google") => screen.findByRole("region", { name });

/** Google's steps are closed as long as Spotify comes first. */
async function openGoogle(user: UserEvent) {
  const google = await part("Google");
  await user.click(within(google).getByRole("button", { name: "Show the steps for Google" }));
  return google;
}
const title = () => screen.getByRole("heading", { level: 1 }).textContent;

beforeEach(() => {
  vi.mocked(leaveFor).mockReset();
});

describe("one service after the other", () => {
  test("Google's steps wait until Spotify is connected", async () => {
    server();
    open("/setup");
    expect(within(await part("Spotify")).getByLabelText("Client ID")).toBeVisible();
    const google = await part("Google");
    expect(google).toHaveTextContent("This comes after Spotify.");
    expect(within(google).queryByLabelText("Client ID")).not.toBeInTheDocument();
    expect(google).not.toHaveTextContent(YOUTUBE_ADDRESS);
  });

  test("who wants to can open them, and close them again", async () => {
    server();
    const { user } = open("/setup");
    const google = within(await openGoogle(user));
    expect(google.getByLabelText("Client secret")).toBeVisible();
    const toggle = google.getByRole("button", { name: "Hide the steps for Google" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveFocus();
    await user.click(toggle);
    expect(google.queryByLabelText("Client secret")).not.toBeInTheDocument();
    expect(google.getByRole("button", { name: "Show the steps for Google" })).toHaveFocus();
  });

  test("once Spotify is connected they are open, without a button", async () => {
    server({ "GET /connections": [spotify, noGoogle] });
    open("/setup");
    const google = await part("Google");
    expect(within(google).getByLabelText("Client secret")).toBeVisible();
    expect(google).not.toHaveTextContent("This comes after Spotify.");
    expect(within(google).queryByRole("button", { name: /the steps/ })).not.toBeInTheDocument();
  });

  test("every step has a name", async () => {
    server({ "GET /connections": [spotify, noGoogle] });
    open("/setup");
    const google = within(await part("Google"));
    expect(google.getAllByRole("heading", { level: 3 }).map((one) => one.textContent)).toEqual([
      "Open Google’s setup",
      "Fill in the form",
      "Paste the client ID and the client secret",
      "Switch on access to YouTube",
      "Connect",
    ]);
  });
});

describe("the steps", () => {
  test("Setup shows both redirect addresses with a copy button", async () => {
    server();
    const { user } = open("/setup");
    await openGoogle(user);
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
    expect(section.getByRole("status")).toHaveTextContent("Press Ctrl+C or ⌘C to copy.");
  });

  test.each<[string, (user: UserEvent) => Promise<unknown>]>([
    ["a copy with the keyboard", (user) => user.copy()],
    ["the focus leaving", (user) => user.tab()],
  ])("the words about the keyboard go away with %s", async (_, act_) => {
    server();
    const { user } = open("/setup");
    const section = within(await part("Spotify"));
    const write = vi.spyOn(navigator.clipboard, "writeText");
    write.mockRejectedValue(new Error("not allowed"));
    await user.click(section.getByRole("button", { name: /^Copy/ }));
    await section.findByText(/Ctrl/);
    await act_(user);
    expect(section.queryByText(/Ctrl/)).not.toBeInTheDocument();
  });

  test("the words about the keyboard go away when the button can copy after all", async () => {
    server();
    const { user } = open("/setup");
    const section = within(await part("Spotify"));
    const write = vi.spyOn(navigator.clipboard, "writeText");
    write.mockRejectedValueOnce(new Error("not allowed"));
    await user.click(section.getByRole("button", { name: /^Copy/ }));
    await section.findByText(/Ctrl/);
    await user.click(section.getByRole("button", { name: /^Copy/ }));
    expect(await section.findByRole("button", { name: /^Copied/ })).toBeVisible();
    expect(section.queryByText(/Ctrl/)).not.toBeInTheDocument();
  });

  test("Setup says to keep Spotify Premium and which Google account to use", async () => {
    server();
    const { user } = open("/setup");
    expect(await part("Spotify")).toHaveTextContent(
      "Keep Spotify Premium until the final check is done.",
    );
    expect(await openGoogle(user)).toHaveTextContent(
      "Sign in with the Google account that created the project. Other accounts won’t work.",
    );
  });

  test("the YouTube API must be enabled, and the pages open next to this one", async () => {
    server();
    const { user } = open("/setup");
    const google = within(await openGoogle(user));
    const link = google.getByRole("link", { name: /^Open YouTube Data API v3/ });
    expect(link).toHaveAttribute(
      "href",
      "https://console.cloud.google.com/apis/library/youtube.googleapis.com",
    );
    for (const one of within(screen.getByRole("main")).getAllByRole("link")) {
      expect(one).toHaveAttribute("target", "_blank");
      expect(one).toHaveAccessibleName(/opens in a new tab/);
    }
  });

  test("they cover what the two services may ask or show on the way", async () => {
    server();
    const { user } = open("/setup");
    const spotifyPart = await part("Spotify");
    expect(spotifyPart).toHaveTextContent(
      "If Spotify asks, accept its terms and confirm your email address.",
    );
    const values = (section: HTMLElement) =>
      within(section)
        .getAllByRole("term")
        .map((one) => [one.textContent, one.nextElementSibling?.textContent]);
    expect(values(spotifyPart)).toContainEqual(["APIs, if Spotify asks", "Web API"]);
    expect(spotifyPart).toHaveTextContent(
      /If Spotify shows an error\s*Compare the address and the client ID with those of your Spotify app\./,
    );
    const googlePart = await openGoogle(user);
    expect(values(googlePart)).toContainEqual(["Box for AI-powered agents", "Leave it empty"]);
    expect(googlePart).toHaveTextContent("Leave Google’s window open until Google is connected.");
    expect(googlePart).toHaveTextContent(
      /If Google shows an error\s*Compare the address and the client ID with those of your Google app\. A new address can take a few minutes to work, sometimes longer\./,
    );
  });

  test("registering is what is free", async () => {
    server();
    open("/setup");
    await part("Google");
    expect(screen.getByRole("main")).toHaveTextContent(
      "Registering is free, needs no coding, and you do it once.",
    );
  });
});

describe("before it is known what is connected", () => {
  test.each(["GET /connections", "GET /migration"])("without %s nothing is claimed", async (route) => {
    const { asked } = server({ [route]: () => new Promise(() => undefined) });
    open("/setup");
    await waitFor(() => {
      expect(asked.map((one) => one.route)).toContain("GET /connections");
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(screen.queryByRole("heading", { level: 1 })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  test("after a clean-up there is nothing to connect any more", async () => {
    server({ "GET /migration": aMove({ state: "finished", cleaned_up: true, test_passed: true }) });
    open("/setup");
    await waitFor(() => {
      expect(window.location.pathname).toBe("/finished");
    });
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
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
    const section = within(await openGoogle(user));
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
    const section = within(await openGoogle(user));
    const show = section.getByRole("button", { name: "Show client secret" });
    await user.click(show);
    expect(section.getByLabelText("Client secret")).toHaveAttribute("type", "text");
    await user.click(section.getByRole("button", { name: "Hide client secret" }));
    expect(section.getByLabelText("Client secret")).toHaveAttribute("type", "password");
  });

  test("an empty field says what is missing and gets the focus", async () => {
    const { asked } = server();
    const { user } = open("/setup");
    const section = within(await openGoogle(user));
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

  test("if Segue stopped, the page says so once and keeps what was typed", async () => {
    const { routes } = server();
    routes["POST /connect/youtube"] = () => {
      vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
      return Promise.reject(new TypeError("Failed to fetch"));
    };
    const { user } = open("/setup");
    const section = within(await openGoogle(user));
    await user.type(section.getByLabelText("Client ID"), "my-id");
    await user.type(section.getByLabelText("Client secret"), "my-secret{Enter}");
    expect(await section.findByRole("alert")).toHaveTextContent("Segue isn’t running.");
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(section.getByLabelText("Client secret")).toHaveValue("my-secret");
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

  describe("with something typed for the other service", () => {
    const SPOTIFY_PAGE = "https://accounts.example/a";

    async function typedForGoogle(keys: string[], more: Record<string, unknown> = {}) {
      const { asked, routes } = server({
        "POST /connect/spotify": { open: SPOTIFY_PAGE },
        "POST /connect/youtube": { open: "https://google.example/a" },
        ...more,
      });
      const { user } = open("/setup");
      const google = within(await openGoogle(user));
      const fields = [google.getByLabelText("Client ID"), google.getByLabelText("Client secret")];
      for (const [index, key] of keys.entries()) {
        if (key !== "") await user.type(fields[index] as HTMLElement, key);
      }
      const spotify = within(await part("Spotify"));
      await user.type(spotify.getByLabelText("Client ID"), "abc{Enter}");
      const sent = () => asked.filter((one) => one.route.startsWith("POST"));
      return { google, spotify, fields, sent, routes, user };
    }

    test("the server remembers it, because leaving empties the page", async () => {
      const { sent } = await typedForGoogle(["my-id", "my-secret"]);
      await waitFor(() => {
        expect(leaveFor).toHaveBeenCalledWith(SPOTIFY_PAGE);
      });
      expect(leaveFor).toHaveBeenCalledOnce();
      expect(sent()).toEqual([
        {
          route: "POST /connect/youtube",
          body: { client_id: "my-id", client_secret: "my-secret" },
        },
        { route: "POST /connect/spotify", body: { client_id: "abc" } },
      ]);
    });

    test.each([
      [["my-id", ""], 1, "Paste the client secret too, or empty the client ID."],
      [["", "my-secret"], 0, "Paste the client ID too, or empty the client secret."],
    ])("half of it cannot be remembered: %j", async (keys, missing, text) => {
      const { fields, sent, user, google } = await typedForGoogle(keys);
      const field = fields[missing] as HTMLElement;
      await waitFor(() => {
        expect(field).toHaveFocus();
      });
      expect(field).toHaveAccessibleDescription(new RegExp(`^${text}`));
      expect(sent()).toEqual([]);
      expect(leaveFor).not.toHaveBeenCalled();
      await user.clear(fields[1 - missing] as HTMLElement);
      await user.click(
        within(await part("Spotify")).getByRole("button", { name: "Connect Spotify" }),
      );
      await waitFor(() => {
        expect(leaveFor).toHaveBeenCalledWith(SPOTIFY_PAGE);
      });
      expect(google.getByLabelText("Client ID")).toBeValid();
    });

    test("if Segue stops after it took them, the page still knows that it has them", async () => {
      const { google, spotify, sent } = await typedForGoogle(["my-id", "my-secret"], {
        "POST /connect/spotify": () => {
          vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
          return Promise.reject(new TypeError("Failed to fetch"));
        },
      });
      expect(await spotify.findByRole("alert")).toHaveTextContent("Segue isn’t running.");
      expect(sent()).toHaveLength(2);
      expect(google.getByRole("button", { name: "Connect Google" })).toBeVisible();
      expect(google.getByRole("button", { name: /^Use other keys/ })).toBeVisible();
      expect(google.queryByLabelText("Client secret")).not.toBeInTheDocument();
      expect(screen.getAllByRole("alert")).toHaveLength(1);
    });

    test("a refusal of the other keys is shown where they were typed", async () => {
      const { google, spotify, fields, sent } = await typedForGoogle(["my-id", "my-secret"], {
        "POST /connect/youtube": refuse(422, "Google’s keys are not valid."),
      });
      expect(await google.findByRole("alert")).toHaveTextContent("Google’s keys are not valid.");
      expect(spotify.queryByRole("alert")).not.toBeInTheDocument();
      expect(google.getByRole("button", { name: "Connect Google" })).toHaveFocus();
      expect(fields[1]).toHaveValue("my-secret");
      expect(sent().map((one) => one.route)).toEqual(["POST /connect/youtube"]);
      expect(leaveFor).not.toHaveBeenCalled();
    });

    test("if Segue does not answer at all, the pressed button says so", async () => {
      const { google, spotify } = await typedForGoogle(["my-id", "my-secret"], {
        "POST /connect/youtube": () => Promise.reject(new TypeError("Failed to fetch")),
      });
      expect(await spotify.findByRole("alert")).toHaveTextContent("Segue isn’t running.");
      expect(google.queryByRole("alert")).not.toBeInTheDocument();
      expect(google.getByLabelText("Client secret")).toHaveValue("my-secret");
    });
  });
});

describe("after a sign-in", () => {
  test("a connected service takes one line", async () => {
    server({ "GET /connections": [spotify, noGoogle] });
    open("/setup");
    const section = await part("Spotify");
    expect(section).toHaveTextContent("Spotify is connected as Jane Doe.");
    expect(within(section).queryByLabelText("Client ID")).not.toBeInTheDocument();
    expect(title()).toBe("Now connect Google");
    expect(within(await part("Google")).getByLabelText("Client ID")).toBeVisible();
  });

  test("signing in again goes straight to the sign-in", async () => {
    const { asked } = server({
      "GET /connections": [spotify, google],
      "POST /connect/youtube": { open: "https://google.example/a" },
    });
    const { user } = open("/setup");
    const section = within(await part("Google"));
    expect(section.queryByLabelText("Client ID")).not.toBeInTheDocument();
    await user.click(section.getByRole("button", { name: /^Sign in again/ }));
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalledWith("https://google.example/a");
    });
    expect(asked.at(-1)).toEqual({ route: "POST /connect/youtube", body: {} });
  });

  test("other keys can be used, and the steps can be closed again", async () => {
    const { asked } = server({
      "GET /connections": [spotify, google],
      "POST /connect/youtube": { open: "https://google.example/a" },
    });
    const { user } = open("/setup");
    const section = within(await part("Google"));
    const other = section.getByRole("button", { name: /^Use other keys/ });
    expect(other).toHaveAttribute("aria-expanded", "false");
    await user.click(other);
    expect(other).toHaveAttribute("aria-expanded", "true");
    expect(other).toHaveFocus();
    expect(section.getByText(YOUTUBE_ADDRESS)).toBeVisible();
    await user.click(other);
    expect(section.queryByLabelText("Client ID")).not.toBeInTheDocument();
    await user.click(other);
    await user.type(section.getByLabelText("Client ID"), "new-id");
    await user.type(section.getByLabelText("Client secret"), "new-secret{Enter}");
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalled();
    });
    expect(asked.at(-1)?.body).toEqual({ client_id: "new-id", client_secret: "new-secret" });
  });

  test("an expired sign-in says so, and one button renews it", async () => {
    const { asked } = server({
      "GET /connections": [spotify, expired],
      "POST /connect/youtube": { open: "https://google.example/a" },
    });
    const { user } = open("/setup");
    const section = await part("Google");
    expect(section).toHaveTextContent("Sign in to Google again to continue.");
    expect(section).not.toHaveTextContent(/paste/i);
    expect(within(section).queryByLabelText("Client ID")).not.toBeInTheDocument();
    expect(within(section).getByRole("button", { name: /^Use other keys/ })).toBeVisible();
    expect(title()).toBe("Access to Google has ended");
    expect(screen.queryByRole("button", { name: /library/ })).not.toBeInTheDocument();
    await user.click(within(section).getByRole("button", { name: "Connect Google" }));
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalledWith("https://google.example/a");
    });
    expect(asked.at(-1)?.body).toEqual({});
  });

  test("an expired sign-in whose keys are lost asks for them", async () => {
    server({ "GET /connections": [spotify, { ...expired, has_keys: false }] });
    open("/setup");
    const section = await part("Google");
    expect(section).toHaveTextContent("Sign in to Google again to continue.");
    expect(within(section).getByLabelText("Client secret")).toBeVisible();
    expect(within(section).queryByRole("button", { name: /other keys/ })).not.toBeInTheDocument();
  });

  test("only a service that was connected before has to be signed in to again", async () => {
    server({ "GET /connections": [{ ...spotify, status: "expired" }, noGoogle] });
    open("/setup");
    const fresh = await part("Google");
    expect(title()).toBe("Access to Spotify has ended");
    expect(fresh).toHaveTextContent(YOUTUBE_ADDRESS);
  });

  test("both sign-ins can have ended", async () => {
    server({ "GET /connections": [{ ...spotify, status: "expired" }, expired] });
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
    server({ "GET /connections": [spotify, triedGoogle] });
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
    [
      "youtube_unreachable",
      "Segue can’t reach YouTube right now. Check this computer’s internet connection, then connect again.",
    ],
    [
      "spotify_unreachable",
      "Segue can’t reach Spotify right now. Check this computer’s internet connection, then connect again.",
    ],
    ["failed", FAILED],
    ["constructor", FAILED], // not a code
  ])("%s", async (code, text) => {
    server();
    open(`/setup?problem=${encodeURIComponent(code)}`);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent.replace(" (opens in a new tab)", "")).toBe(text);
    expect(window.location.search).toBe("");
  });

  test("the same button is right there, and nothing has to be pasted again", async () => {
    const { asked } = server({
      "GET /connections": [spotify, triedGoogle],
      "POST /connect/youtube": { open: "https://google.example/a" },
    });
    const { user } = open("/setup?problem=api_off");
    const link = within(await screen.findByRole("alert")).getByRole("link", { name: /^Enable it/ });
    expect(link).toHaveAttribute(
      "href",
      "https://console.cloud.google.com/apis/library/youtube.googleapis.com",
    );
    const section = await part("Google");
    expect(section).toHaveTextContent("Segue still has your client ID and secret.");
    expect(section).toHaveTextContent(YOUTUBE_ADDRESS); // to compare it, if Google complained
    expect(within(section).queryByLabelText("Client ID")).not.toBeInTheDocument();
    expect(screen.getByRole("main")).not.toHaveTextContent("One more app to register");
    await user.click(within(section).getByRole("button", { name: "Connect Google" }));
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalledWith("https://google.example/a");
    });
    expect(asked.at(-1)?.body).toEqual({});
  });

  test("after a restart the keys are gone, and the fields are back", async () => {
    const { routes } = server({ "GET /connections": [spotify, triedGoogle] });
    routes["POST /connect/youtube"] = () => {
      routes["GET /connections"] = [spotify, noGoogle];
      return refuse(422, "Paste them first.");
    };
    const { user } = open("/setup");
    const section = within(await part("Google"));
    await user.click(section.getByRole("button", { name: "Connect Google" }));
    expect(await section.findByRole("alert")).toHaveTextContent("Paste them first.");
    const id = await section.findByLabelText("Client ID");
    await waitFor(() => {
      expect(id).toHaveFocus();
    });
    expect(section.getByText(YOUTUBE_ADDRESS)).toBeVisible();
    expect(leaveFor).not.toHaveBeenCalled();
  });

  test("back from an error on Google’s own page, the keys are known", async () => {
    const { routes } = server({
      "GET /connections": [spotify, noGoogle],
      "POST /connect/youtube": { open: "https://google.example/a" },
    });
    const { user } = open("/setup");
    const section = within(await part("Google"));
    await user.type(section.getByLabelText("Client ID"), "my-id");
    await user.type(section.getByLabelText("Client secret"), "my-secret");
    await user.click(section.getByRole("button", { name: "Connect Google" }));
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalled();
    });
    routes["GET /connections"] = [spotify, triedGoogle];
    act(() => {
      window.dispatchEvent(new Event("visibilitychange")); // what a browser sends on Back
    });
    await waitFor(() => {
      expect(section.queryByLabelText("Client ID")).not.toBeInTheDocument();
    });
    expect(section.getByRole("button", { name: "Connect Google" })).toHaveFocus();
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
    const [shown] = await screen.findAllByText("Reading liked songs: 50 of 1,000");
    expect(shown).toBeVisible();
    await waitFor(() => {
      expect(shown).toHaveFocus(); // the button that was pressed has gone
    });
    expect(shown).not.toHaveAttribute("role");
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

  test("when a read fails, the button takes the focus back", async () => {
    const { routes } = server({
      "GET /connections": [spotify, google],
      "POST /library/read": () => {
        routes["GET /library"] = aLibrary({ reading: "Starting to read your Spotify library" });
        return Response.json({ reading: true }, { status: 202 });
      },
    });
    const { user } = open("/setup");
    const button = await read();
    const region = within(screen.getByRole("main")).getByRole("status");
    await user.click(button);
    await waitFor(() => {
      expect(region).toHaveTextContent("Starting to read your Spotify library");
    });
    routes["GET /library"] = aLibrary({ problem: "Spotify is busy right now." });
    expect(await screen.findByRole("alert", undefined, { timeout: 3000 })).toBeVisible();
    await waitFor(async () => {
      expect(await read()).toHaveFocus();
    });
    expect(region).toBeInTheDocument(); // the same one all the time
    await waitFor(() => {
      expect(region).toBeEmptyDOMElement();
    });
  });

  test("an old error about the library does not count while it is not needed", async () => {
    const { routes } = server({
      "GET /connections": [spotify, google],
      "GET /library": refuse(503, "YouTube is busy."),
    });
    open("/setup");
    await screen.findByRole("alert");
    routes["GET /connections"] = [spotify, expired];
    act(() => {
      FakeEventSource.send({ type: "state", state: "choosing", reason: null });
    });
    await waitFor(() => {
      expect(title()).toBe("Access to Google has ended");
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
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
