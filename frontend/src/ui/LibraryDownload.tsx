import { exportAddress } from "../api/client";

/** The two files that keep the library, for the end of a sentence. */
export function LibraryDownload({ action = "Download your library" }: { action?: string }) {
  return (
    <>
      <a href={exportAddress("json")}>{action} as JSON</a> or{" "}
      <a href={exportAddress("csv")}>
        <span className="unseen">{action} </span>as CSV
      </a>
      .
    </>
  );
}

/** At the end of the move, both before the clean-up and after it. */
export function LibraryToKeep() {
  return (
    <p>
      Your list of songs is here to keep: <LibraryDownload action="download it" />
    </p>
  );
}
