import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router";
import type { MoveState } from "./api/client";
import { useEvents } from "./api/events";
import { queries } from "./api/queries";
import { ByHand } from "./screens/ByHand";
import { Choose } from "./screens/Choose";
import { Finished } from "./screens/Finished";
import { Home } from "./screens/Home";
import { NeedsYou } from "./screens/NeedsYou";
import { Privacy } from "./screens/Privacy";
import { Settings } from "./screens/Settings";
import { Setup } from "./screens/Setup";
import { Start } from "./screens/Start";
import { Test } from "./screens/Test";
import { Notice } from "./ui/Notice";
import { LastPage, Page } from "./ui/Page";
import { useDailyNotification } from "./ui/notifications";

/** The screens that fit each state. The first one is where the start address leads. */
const FITTING: Record<MoveState, [string, ...string[]]> = {
  choosing: ["/choose", "/setup", "/test"],
  testing: ["/test"],
  test_check: ["/test"],
  ready: ["/start", "/choose"],
  running: ["/", "/setup"],
  checking: ["/", "/setup"],
  paused: ["/", "/setup", "/test"],
  finished: ["/finished"],
};
const ALWAYS_OPEN = ["/settings", "/privacy", "/needs-you", "/by-hand"];

export function App() {
  useEvents();
  useDailyNotification();
  useLeaveWhatNoLongerFits();
  const lastPage = useRef<string>(undefined);
  return (
    <LastPage value={lastPage}>
      <Routes>
        <Route path="/" element={<StartAddress />} />
        <Route path="/setup" element={<Setup />} />
        <Route path="/choose" element={<Choose />} />
        <Route path="/test" element={<Test />} />
        <Route path="/start" element={<Start />} />
        <Route path="/finished" element={<Finished />} />
        <Route path="/needs-you" element={<NeedsYou />} />
        <Route path="/by-hand" element={<ByHand />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/privacy" element={<Privacy />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </LastPage>
  );
}

/** The start address: the shelf while the move is on, otherwise the way to the right screen. */
function StartAddress() {
  const move = useQuery(queries.move);
  const isChoosing = move.data?.state === "choosing";
  const connections = useQuery({ ...queries.connections, enabled: isChoosing });
  const connected = connections.data?.filter((one) => one.status === "connected").length;
  const areConnected = isChoosing && connected === 2;
  // Slow after a sign-in, so it is only asked for if the answer matters.
  const library = useQuery({ ...queries.library, enabled: areConnected });

  // A query that is not in use can still hold an old error.
  const error =
    move.error ?? (isChoosing ? connections.error : null) ?? (areConnected ? library.error : null);
  if (error) {
    return (
      <Page title="Your move can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  if (move.data === undefined) return null;
  const isTestPaused = move.data.state === "paused" && !move.data.test_passed;
  const screen = isTestPaused ? "/test" : FITTING[move.data.state][0];
  if (screen === "/") return <Home move={move.data} />;
  if (!isChoosing) return <Navigate to={screen} replace />;
  if (connected === undefined) return null;
  if (connected < 2 || library.data?.lists.length === 0) return <Navigate to="/setup" replace />;
  if (library.data) return <Navigate to={screen} replace />;
  return (
    <Page title="Choose what to move">
      <p>Reading your YouTube playlists.</p>
    </Page>
  );
}

/** When the state changes, in this tab or another one, an open screen may be over. The start address
 * leads on by itself: two redirects at once would end at an address that shows nothing. */
function useLeaveWhatNoLongerFits(): void {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const state = useQuery(queries.move).data?.state;
  const before = useRef(state);
  useEffect(() => {
    if (state === undefined || state === before.current) return;
    const isChange = before.current !== undefined;
    before.current = state;
    if (isChange && !["/", ...FITTING[state], ...ALWAYS_OPEN].includes(pathname)) {
      void navigate("/", { replace: true });
    }
  }, [state, pathname, navigate]);
}
