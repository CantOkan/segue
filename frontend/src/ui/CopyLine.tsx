import { Fragment, useEffect, useRef, useState } from "react";
import { Button } from "./Button";

/** A value that has to be pasted somewhere else, exactly as it is. */
export function CopyLine({ value, what }: { value: string; what: string }) {
  const text = useRef<HTMLSpanElement>(null);
  const [isCopied, setIsCopied] = useState(false);

  useEffect(() => {
    if (!isCopied) return;
    const timer = setTimeout(() => {
      setIsCopied(false);
    }, 2000);
    return () => {
      clearTimeout(timer);
    };
  }, [isCopied]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setIsCopied(true);
    } catch {
      // The browser does not let pages copy. Then the value is at least ready for the keyboard.
      if (text.current) window.getSelection()?.selectAllChildren(text.current);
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
      <span className="unseen" role="status">
        {isCopied && `${what.charAt(0).toUpperCase()}${what.slice(1)} copied`}
      </span>
    </div>
  );
}
