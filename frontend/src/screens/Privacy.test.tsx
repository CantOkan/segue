import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { aMove, fakeApi } from "../test/fakeApi";
import { open } from "../test/open";

test("Privacy says what is stored, how to delete it, and links Google’s own pages", async () => {
  fakeApi({ "GET /migration": aMove() });
  open("/privacy");
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(
    "Your data stays on this computer",
  );
  const text = screen.getByRole("main").textContent;
  for (const word of [
    "client IDs",
    "client secret",
    "encrypted",
    "APP_SECRET_KEY",
    "YouTube API Services",
    "Remove access and data",
    "30 days",
    "docker compose down -v --rmi local",
    "backend/data",
    "The permission you gave at Spotify stays until you remove it yourself",
  ]) {
    expect(text).toContain(word);
  }
  const addresses = screen.getAllByRole("link").map((link) => link.getAttribute("href"));
  expect(addresses).toContain("https://policies.google.com/privacy");
  expect(addresses).toContain("https://security.google.com/settings/security/permissions");
  expect(addresses).toContain("https://www.spotify.com/account/apps/");
});
