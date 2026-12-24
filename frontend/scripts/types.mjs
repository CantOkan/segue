// Writes src/api/types.ts from the API's own schema. With --check it only compares, and fails if
// the committed file is out of date.
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import openapiTS, { astToString } from "openapi-typescript";

const target = new URL("../src/api/types.ts", import.meta.url);
const backend = fileURLToPath(new URL("../../backend", import.meta.url));

const schema = execFileSync("uv", ["run", "python", "-m", "segue.schema"], {
  cwd: backend,
  encoding: "utf8",
  stdio: ["ignore", "pipe", "inherit"],
});
const types = `// Made by "npm run types" from the API's schema. Do not edit.\n\n${astToString(
  await openapiTS(JSON.parse(schema)),
)}`;

if (!process.argv.includes("--check")) {
  writeFileSync(target, types);
} else if (readFileSync(target, "utf8") !== types) {
  console.error('src/api/types.ts is out of date. Run "npm run types" and commit the result.');
  process.exit(1);
}
