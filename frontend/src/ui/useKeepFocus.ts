import { type FocusEvent, useEffect, useRef } from "react";

/** For an element whose content changes. If the button that has the focus goes away, `next` gives
 * the focus to what took its place. Otherwise it falls back to the top of the page. */
export function useKeepFocus(next: () => void) {
  const focusedRef = useRef<Element>(null);

  useEffect(() => {
    if (focusedRef.current?.isConnected !== false) return;
    focusedRef.current = null;
    if (document.activeElement === document.body) next();
  });

  return {
    onFocus: (event: FocusEvent) => {
      focusedRef.current = event.target;
    },
    onBlur: () => {
      focusedRef.current = null;
    },
  };
}
