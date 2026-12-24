import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BrowserRouter } from "react-router";
import { App } from "../App";
import { newQueryClient } from "../api/queries";

/** Opens the whole interface at this address, as a browser does. */
export function open(address: string) {
  window.history.replaceState(null, "", address);
  const user = userEvent.setup();
  const queries = newQueryClient();
  render(
    <QueryClientProvider client={queries}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>,
  );
  return { user, queries };
}
