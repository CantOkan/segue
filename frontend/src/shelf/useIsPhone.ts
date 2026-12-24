import { useSyncExternalStore } from "react";

const PHONE = "(max-width: 640px)"; // as in the style sheets

export function useIsPhone(): boolean {
  return useSyncExternalStore(subscribe, () => window.matchMedia(PHONE).matches);
}

function subscribe(tell: () => void): () => void {
  const media = window.matchMedia(PHONE);
  media.addEventListener("change", tell);
  return () => {
    media.removeEventListener("change", tell);
  };
}
