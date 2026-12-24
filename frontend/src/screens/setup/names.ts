import type { Service } from "../../api/client";

/** People sign in to Google, not to YouTube. */
export const SERVICE_NAMES: Record<Service, string> = { spotify: "Spotify", youtube: "Google" };
