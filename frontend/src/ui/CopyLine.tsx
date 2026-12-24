import { Fragment, useEffect, useRef, useState } from "react";
import { Button } from "./Button";

/** A value that has to be pasted somewhere else, exactly as it is. */
export function CopyLine({ value, what }: { value: string; what: string }) {
  const text = useRef<HTMLSpanElement>(null);
  const [result, setResult] = useState<"copied" | "blocked">();
  const isCopied = result === "copied";

  useEffect(() => {
    if (result === undefined) return;
    const forget = () => {
      setResult(undefined);
    };
    if (result === "copied") {
      const timer = setTimeout(forget, 2000);
      return () => {
        clearTimeout(timer);
      };
    }
    // Until it is copied or the person goes on. In Safari a click gives a button no focus that
    // could leave it, so the next element that gets the focus counts too.
    const ends = ["copy", "focusout", "focusin"];
    for (const type of ends) document.addEventListener(type, forget);
    return () => {
      for (const type of ends) document.removeEventListener(type, forget);
    };
  }, [result]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setResult("copied");
    } catch {
      // The browser does not let pages copy. Then the value is at least ready for the keyboard.
      if (text.current) window.getSelection()?.selectAllChildren(text.current);
      setResult("blocked");
    }
  }

  return (
    <div className="copy-line">
      <span ref={text}>
        {value.split(/(?<=\/)/).map((piece, index) => (
          <Fragment key={index}>
            {piece}
            <wbr />
          </Fragment>
        ))}
      </span>
      <Button onClick={() => void copy()}>
        {isCopied ? "Copied" : "Copy"} <span className="unseen">{what}</span>
      </Button>
      <span className={result === "blocked" ? undefined : "unseen"} role="status">
        {isCopied && `${what.charAt(0).toUpperCase()}${what.slice(1)} copied`}
        {result === "blocked" && "Press Ctrl+C or ⌘C to copy."}
      </span>
    </div>
  );
}
