import { exportAddress } from "../api/client";

/** One sentence with the two files that keep the library. */
export function LibraryDownload() {
  return (
    <>
      <a href={exportAddress("json")}>Download your library as JSON</a> or{" "}
      <a href={exportAddress("csv")}>
        <span className="unseen">Download your library </span>as CSV
      </a>
      .
    </>
  );
}
