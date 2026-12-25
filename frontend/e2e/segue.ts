// What every browser test needs: the app and the world around it, which `tests/e2e_app.py` in the
// backend serves, and a look at everything that goes wrong without being seen.

import { type Page, test as base, expect } from "@playwright/test";

export interface Playlist {
  title: string;
  songs: string[];
}

/** Songs as "Title by Artist", in the order in which a service has them. */
interface Songs {
  likes: string[];
  playlists: Playlist[];
}

interface Clock {
  now: string;
  next_reset: string;
}

interface Start {
  library?: "few" | "small" | "modest" | "unsure" | "typical" | "whole";
  /** Where the move is, by the names in `tests/scenes.py`. Without one nothing has begun. */
  scene?: string;
  /** After so many searches YouTube refuses the rest of the day. */
  searches?: number;
}

const DAY = 86_400_000;

/** The board of today, once none of its songs waits any more. "Today" is what the page takes for
 * it, so after midnight this is another board. */
export const todayIsDone = (page: Page) =>
  page.getByRole("listbox", { name: /^Today, (?!.*waiting)/ });

export class Segue {
  constructor(private readonly page: Page) {}

  /** A new app, and a browser with the same time. Returns what is on Spotify. */
  async reset(start: Start = {}): Promise<Songs> {
    const { now, spotify } = await this.post<Clock & { spotify: Songs }>("reset", start);
    await this.page.clock.install({ time: now });
    return spotify;
  }

  /** To the moment at which YouTube's next day begins, or so many days later.
   *
   * `wasClosed`: Segue did not run meanwhile. */
  async nextDay({ days = 1, wasClosed = false } = {}): Promise<void> {
    const { next_reset } = await this.get<Clock>("clock");
    const next = Date.parse(next_reset) + (days - 1) * DAY;
    const now = await this.page.evaluate(() => Date.now());
    await this.page.clock.fastForward(next - now);
    // Whoever waits for the end of the new day must not find that of the old one.
    await expect(todayIsDone(this.page)).toHaveCount(0);
    await this.post("next-day", { days, was_closed: wasClosed });
  }

  /** The next call of this endpoint of YouTube gets this error. */
  async failNext(endpoint: string, status: number, reason: string): Promise<void> {
    await this.post("fail-next", { endpoint, status, reason });
  }

  /** As if the user had removed Segue at Google. */
  async endGoogleAccess(): Promise<void> {
    await this.post("end-google-access");
  }

  /** The user has cancelled Spotify Premium, and Spotify refuses everything from now on. */
  async endPremium(): Promise<void> {
    await this.post("end-premium");
  }

  /** The songs of a scene that stands still move again. */
  async goOn(): Promise<void> {
    await this.post("go-on");
  }

  /** What is on YouTube. `likes_sent` has a song twice if Segue has sent its like twice. */
  async youtube(): Promise<Songs & { likes_sent: string[] }> {
    return this.get("youtube");
  }

  private async get<T>(what: string): Promise<T> {
    const answer = await this.page.request.get(`/__test__/${what}`);
    expect(answer.ok(), `${what}: ${await answer.text()}`).toBe(true);
    return (await answer.json()) as T;
  }

  private async post<T>(what: string, options: object = {}): Promise<T> {
    // A scene on day 10 takes a while. The time limit of the test is enough.
    const answer = await this.page.request.post(`/__test__/${what}`, { data: options, timeout: 0 });
    expect(answer.ok(), `${what}: ${await answer.text()}`).toBe(true);
    return (await answer.json()) as T;
  }
}

export const test = base.extend<{ segue: Segue; faults: undefined }>({
  segue: async ({ page }, provide) => {
    await provide(new Segue(page));
  },

  /** Fails any test in which a page has asked another computer, crashed, or logged an error. */
  faults: [
    async ({ context }, provide) => {
      const faults: string[] = [];
      context.on("request", (request) => {
        const { protocol, hostname } = new URL(request.url());
        const isHere = hostname === "127.0.0.1" || ["data:", "blob:"].includes(protocol);
        if (!isHere) faults.push(`asked another computer: ${request.url()}`);
      });
      context.on("response", (response) => {
        if (response.status() === 500) faults.push(`the app crashed: ${response.url()}`);
      });
      context.on("weberror", (error) => {
        faults.push(`the page crashed: ${error.error().message}`);
      });
      context.on("console", (message) => {
        // The browser logs every refusal of the app too, and the page shows those.
        const isRefusal = message.text().startsWith("Failed to load resource");
        if (message.type() === "error" && !isRefusal) faults.push(`logged: ${message.text()}`);
      });
      await provide(undefined);
      expect(faults).toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
