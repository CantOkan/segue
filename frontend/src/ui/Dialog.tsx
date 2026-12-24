import { type ReactNode, type RefObject, useId, useLayoutEffect, useRef } from "react";

interface Props {
  title: string;
  /** Gets the focus: the answer that changes nothing. */
  firstFocus: RefObject<HTMLElement | null>;
  /** Also for the Escape key. */
  onClose: () => void;
  /** Read out together with the title. */
  text: ReactNode;
  /** The answers. */
  children: ReactNode;
}

/** A question that has to be answered before anything else. It is open as long as it is drawn. */
export function Dialog({ title, firstFocus, onClose, text, children }: Props) {
  const id = useId();
  const dialog = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const element = dialog.current;
    element?.showModal();
    firstFocus.current?.focus();
    return () => {
      element?.close(); // which gives the focus back to the button that opened it
    };
  }, [firstFocus]);

  return (
    <dialog
      ref={dialog}
      aria-labelledby={id}
      aria-describedby={`${id}-text`}
      onClose={(event) => {
        if (!event.currentTarget.open) onClose(); // the event comes late, maybe after a new start
      }}
    >
      <h2 id={id}>{title}</h2>
      <div id={`${id}-text`}>{text}</div>
      {children}
    </dialog>
  );
}
