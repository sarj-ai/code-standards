import { readFileSync } from "node:fs";
import { join } from "node:path";

const STRICT_FLAGS = [
  "strict",
  "strictNullChecks",
  "noImplicitAny",
  "noUncheckedIndexedAccess",
  "exactOptionalPropertyTypes",
  "erasableSyntaxOnly",
] as const;

const directory = process.argv[2] ?? ".";
for (const file of ["base.json", "strict.json", "react.json", "next.json"]) {
  const parsed: unknown = JSON.parse(readFileSync(join(directory, file), "utf8"));
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error(`${file} must be a JSON object`);
  }
  const config = parsed as { readonly extends?: unknown; readonly compilerOptions?: Record<string, unknown> };
  if ((file === "react.json" || file === "next.json") && config.extends !== "./strict.json") {
    throw new Error(`${file} must extend ./strict.json`);
  }
  const options = config.compilerOptions;
  if (options !== undefined) {
    for (const flag of STRICT_FLAGS) {
      if (options[flag] === false) {
        throw new Error(`${file} must not disable strict compiler option ${flag}`);
      }
    }
    if (options["skipLibCheck"] === true) {
      throw new Error(`${file} must not enable skipLibCheck`);
    }
  }
}
