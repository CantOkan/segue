import {
  type ReactNode,
  type RefObject,
  createContext,
  useContext,
  useEffect,
  useRef,
} from "react";
import { useLocation } from "react-router";
import { firstSentence } from "../copy/move";
import { Footer } from "./Footer";
import { Header } from "./Header";
import { useKeepFocus } from "./useKeepFocus";

/** The address whose heading was shown last. `App` holds it, because each screen has its own `Page`. */
export const LastPage = createContext<RefObject<string | undefined>>({ current: undefined });

interface Props {
  /** The one h1. It says what is going on, not what the page is called. */
  title: string;
  lead?: ReactNode;
  /** A short way with little on it: a narrow column with the heading in the middle. */
  isNarrow?: boolean;
  /** Stands above the heading. */
  above?: ReactNode;
  children?: ReactNode;
}

export function Page({ title, lead, isNarrow = false, above, children }: Props) {
  const { pathname } = useLocation();
  const heading = useRef<HTMLHeadingElement>(null);
  const lastPageRef = useContext(LastPage);

  useEffect(() => {
    document.title = `${title} – Segue`;
  }, [title]);

  // Tells people who cannot see it that this is another page. Not on the first one: the browser
  // reads that out itself.
  useEffect(() => {
    const last = lastPageRef.current;
    if (last !== undefined && last !== pathname) heading.current?.focus();
    lastPageRef.current = pathname;
  }, [pathname, lastPageRef]);

  // What was clicked is gone, because the page now shows the next thing.
  const keepFocus = useKeepFocus(() => {
    heading.current?.focus();
  });

  return (
    <div className={isNarrow ? "page narrow" : "page"}>
      <a
        className="skip"
        href="#content"
        onClick={(event) => {
          event.preventDefault(); // the address stays as it is
          heading.current?.focus();
        }}
      >
        Skip to the content
      </a>
      <Header />
      <main {...keepFocus}>
        {above}
        <h1 id="content" tabIndex={-1} ref={heading}>
          <Sentences text={title} />
        </h1>
        {lead !== undefined && <p className="lead">{lead}</p>}
        {children}
      </main>
      <Footer />
    </div>
  );
}

/** A second sentence that does not fit next to the first one begins a new line. */
function Sentences({ text }: { text: string }) {
  const [first, rest] = firstSentence(text);
  if (rest === "") return text;
  return (
    <>
      <span>{first}</span> <span>{rest}</span>
    </>
  );
}
