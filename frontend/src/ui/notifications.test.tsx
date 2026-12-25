import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Move } from "../api/client";
import { FakeEventSource, aMove, aShelf, fakeApi, google, limits, spotify } from "../test/fakeApi";
import { open } from "../test/open";

interface Sent {
  title: string;
  options?: NotificationOptions;
  close: ReturnType<typeof vi.fn>;
  onclick: (() => void) | null;
}

let sent: Sent[] = [];
let permission: NotificationPermission = "default";
let requestPermission = vi.fn<() => Promise<NotificationPermission>>();

class FakeNotification {
  static get permission(): NotificationPermission {
    return permission;
  }
  static requestPermission(): Promise<NotificationPermission> {
    return requestPermission();
  }
  close = vi.fn();
  onclick: (() => void) | null = null;
  constructor(title: string, options?: NotificationOptions) {
    sent.push({ title, options, close: this.close, onclick: null });
  }
}

const originalNotification = globalThis.Notification;

function server(move: Partial<Move> = {}) {
  const shelf = {
    ...aShelf(["moved", "moved"], ["waiting", "waiting"]),
    next: { starts_at: "2026-12-24T08:05:00Z", songs: 84 },
  };
  return fakeApi({
    "GET /migration": aMove({ state: "running", test_passed: true, ...move }),
    "GET /migration/shelf": shelf,
    "GET /connections": [spotify, google],
    "GET /limits": limits,
  });
}

beforeEach(() => {
  localStorage.clear();
  sent = [];
  permission = "default";
  requestPermission = vi.fn(() => {
    permission = "granted";
    return Promise.resolve("granted" as const);
  });
  vi.stubEnv("TZ", "Europe/Istanbul");
  vi.spyOn(navigator, "language", "get").mockReturnValue("en-GB");
  vi.useFakeTimers({
    now: new Date("2026-12-23T18:00Z"),
    toFake: ["Date"],
    shouldAdvanceTime: true,
  });
  Object.defineProperty(globalThis, "Notification", {
    configurable: true,
    writable: true,
    value: FakeNotification,
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  Object.defineProperty(globalThis, "Notification", {
    configurable: true,
    writable: true,
    value: originalNotification,
  });
});

describe("daily completion notifications", () => {
  test("can be enabled from the home screen and turned off again", async () => {
    const user = userEvent.setup();
    server();
    open("/");
    const button = await screen.findByRole("button", {
      name: "Notify when today’s songs are done",
    });
    await user.click(button);
    expect(requestPermission).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("button", { name: "Turn off notifications" })).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Turn off notifications" }));
    expect(
      await screen.findByRole("button", { name: "Notify when today’s songs are done" }),
    ).toBeVisible();
  });

  test("notifies when today’s songs finish moving", async () => {
    permission = "granted";
    const { routes } = server();
    open("/");
    await screen.findByRole("heading", { level: 1, name: "Today’s songs are moving." });
    expect(sent).toHaveLength(0);

    routes["GET /migration"] = aMove({
      state: "running",
      test_passed: true,
      waiting_for: "tomorrow",
    });
    act(() => {
      FakeEventSource.send({ type: "state", state: "running", reason: null });
    });

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.title).toBe("Today’s songs are done. The next 84 start at 11:05.");
    expect(sent[0]?.options).toEqual({
      body: "2 of 4 songs moved.",
      tag: "segue-daily-done",
    });
  });

  test("does not notify on initial load if today is already done", async () => {
    permission = "granted";
    server({ waiting_for: "tomorrow" });
    open("/");
    await screen.findByRole("heading", { level: 1 });
    expect(sent).toHaveLength(0);
  });

  test("does not notify when notifications are turned off", async () => {
    permission = "granted";
    localStorage.setItem("segue-notify", "off");
    const { routes } = server();
    open("/");
    await screen.findByRole("heading", { level: 1, name: "Today’s songs are moving." });

    routes["GET /migration"] = aMove({
      state: "running",
      test_passed: true,
      waiting_for: "tomorrow",
    });
    act(() => {
      FakeEventSource.send({ type: "state", state: "running", reason: null });
    });
    await screen.findByRole("heading", {
      level: 1,
      name: "Today’s songs are done. The next 84 start at 11:05.",
    });
    expect(sent).toHaveLength(0);
  });

  test("shows disabled button when notifications are blocked", async () => {
    permission = "denied";
    server();
    open("/");
    const button = await screen.findByRole("button", { name: "Notifications are blocked" });
    expect(button).toBeDisabled();
  });
});
