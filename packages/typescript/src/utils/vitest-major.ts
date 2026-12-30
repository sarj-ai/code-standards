/** @fileoverview vitest-major — the Vitest major version that runs a test file. */

import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const MAJOR_BY_DIRECTORY = new Map<string, number | null>();
const DEPENDENCY_FIELDS = ["devDependencies", "dependencies", "peerDependencies"] as const;

/** The closest package.json that names Vitest decides; where it gives no plain version, the installed one does. */
export function vitestMajor(filename: string): number | null {
  const directory = dirname(filename);
  const known = MAJOR_BY_DIRECTORY.get(directory);
  if (known !== undefined) return known;
  const major = declaredMajor(directory) ?? majorOf(field(loadManifest(filename, "vitest/package.json"), "version"));
  MAJOR_BY_DIRECTORY.set(directory, major);
  return major;
}

function declaredMajor(directory: string): number | null {
  const path = join(directory, "package.json");
  const manifest = loadManifest(path, path);
  const declared = DEPENDENCY_FIELDS.map((name) => field(field(manifest, name), "vitest")).find((range) => range !== undefined);
  if (declared !== undefined) return majorOf(declared);
  const parent = dirname(directory);
  return parent === directory ? null : declaredMajor(parent);
}

function loadManifest(from: string, specifier: string): unknown {
  try {
    return createRequire(from)(specifier);
  } catch {
    // eslint-disable-next-line @sarj/no-sentinel-return-on-catch -- A folder without this manifest is the normal case on the way up; the caller reads null as "version unknown" and stays silent.
    return null;
  }
}

function field(value: unknown, key: string): unknown {
  return typeof value === "object" && value !== null ? Reflect.get(value, key) : undefined;
}

/** The lowest major of a plain version or range such as `^5.1.2`; a union, tag or protocol is unknown. */
function majorOf(version: unknown): number | null {
  const major = typeof version === "string" ? /^[~^=]?(\d+)(?:\.[\dx*]+){0,2}$/u.exec(version)?.[1] : undefined;
  return major === undefined ? null : Number(major);
}
