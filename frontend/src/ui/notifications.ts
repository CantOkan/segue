import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { Move, Shelf } from "../api/client";
import { queries } from "../api/queries";
import { waiting } from "../copy/limits";
import { count, number } from "../copy/words";

const KEY = "segue-notify";

type Choice = "on" | "off" | null;

function isSupported(): boolean {
  return typeof Notification !== "undefined";
}

function remembered(): Choice {
  try {
    const value = localStorage.getItem(KEY);
    return value === "on" || value === "off" ? value : null;
  } catch {
    return null;
  }
}

function remember(choice: "on" | "off"): void {
  try {
    localStorage.setItem(KEY, choice);
  } catch {
    // Then the choice holds until the page is closed.
  }
}

function isEnabled(): boolean {
  return isSupported() && Notification.permission === "granted" && remembered() !== "off";
}

/** Browser notifications for when a day's songs finish moving. */
export function useNotifications() {
  const supported = isSupported();
  const [permission, setPermission] = useState<NotificationPermission>(() =>
    supported ? Notification.permission : "denied",
  );
  const [choice, setChoice] = useState<Choice>(remembered);

  const enabled = supported && permission === "granted" && choice !== "off";
  const blocked = supported && permission === "denied";

  const toggle = async () => {
    if (!supported) return;
    if (enabled) {
      setChoice("off");
      remember("off");
      return;
    }
    if (Notification.permission === "granted") {
      setPermission("granted");
      setChoice("on");
      remember("on");
      return;
    }
    if (Notification.permission === "default") {
      const result = await Notification.requestPermission();
      setPermission(result);
      if (result === "granted") {
        setChoice("on");
        remember("on");
      }
      return;
    }
    setPermission("denied");
  };

  return { supported, enabled, blocked, toggle };
}

/** Sends a browser notification when today's songs finish moving, or when the whole move ends.
 * Runs once, in `App`, so it also fires when another screen is open. */
export function useDailyNotification(): void {
  const client = useQueryClient();
  const move = useQuery(queries.move).data;
  const before = useRef<Pick<Move, "state" | "waiting_for">>(undefined);

  useEffect(() => {
    if (move === undefined) return;
    const prev = before.current;
    before.current = { state: move.state, waiting_for: move.waiting_for };
    if (prev === undefined || !isEnabled()) return;

    const shelf = client.getQueryData(queries.shelf.queryKey);
    const isActive = (state: Move["state"]) => state === "running" || state === "checking";

    if (
      isActive(move.state) &&
      move.waiting_for === "tomorrow" &&
      prev.waiting_for !== "tomorrow"
    ) {
      const title =
        shelf?.next !== undefined && shelf.next !== null
          ? waiting(new Date(shelf.next.starts_at), shelf.next.songs)
          : "Today’s songs are done.";
      send(title, progressOf(shelf), "segue-daily-done");
    } else if (move.state === "finished" && isActive(prev.state)) {
      send("Your move is done.", progressOf(shelf), "segue-finished");
    }
  }, [client, move]);
}

function progressOf(shelf: Shelf | undefined): string | undefined {
  if (shelf === undefined) return undefined;
  return `${number(shelf.moved)} of ${count(shelf.total, "song")} moved.`;
}

function send(title: string, body: string | undefined, tag: string): void {
  const notice = new Notification(title, { body, tag });
  notice.onclick = () => {
    window.focus();
    notice.close();
  };
}
