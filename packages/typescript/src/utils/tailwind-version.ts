/** @fileoverview tailwind-version — the Tailwind CSS major.minor version declared for a source file. */

import { createRequire } from "node:module";
import { dirname, join } from "node:path";

export interface TailwindVersion {
  readonly major: number;
  readonly minor: number;
}

interface ParsedSemver {
  readonly major: number;
  readonly minor: number;
  readonly hasMinor: boolean;
}

const VERSION_BY_DIRECTORY = new Map<string, TailwindVersion | null>();
const DEPENDENCY_FIELDS = ["dependencies", "devDependencies", "peerDependencies"] as const;
const SEMVER_RE = /^[~^=]?(?<major>\d+)(?:\.(?<minor>\d+))?(?:\.[\dx*]+)?$/u;

/** The closest package.json that names Tailwind CSS decides; when it gives only a major version, the installed manifest refines the minor version. */
export function tailwindVersion(filename: string): TailwindVersion | null {
  const directory = dirname(filename);
  const known = VERSION_BY_DIRECTORY.get(directory);
  if (known !== undefined) return known;
  const version = resolveVersion(directory);
  VERSION_BY_DIRECTORY.set(directory, version);
  return version;
}

function resolveVersion(directory: string): TailwindVersion | null {
  const declared = declaredVersion(directory);
  if (declared === null) return null;
  if (declared.hasMinor) return { major: declared.major, minor: declared.minor };
  const installedManifest = loadManifest(declared.manifestPath, "tailwindcss/package.json");
  const installedVersion: unknown =
    typeof installedManifest === "object" && installedManifest !== null
      ? Reflect.get(installedManifest, "version")
      : undefined;
  const installed = parseVersion(installedVersion);
  if (installed !== null && installed.major === declared.major) {
    return { major: installed.major, minor: installed.minor };
  }
  return { major: declared.major, minor: 0 };
}

function declaredVersion(
  directory: string,
): (ParsedSemver & { readonly manifestPath: string }) | null {
  const manifestPath = join(directory, "package.json");
  const manifest = loadManifest(manifestPath, manifestPath);
  const declared = readTailwindRange(manifest);
  if (declared !== undefined) {
    const parsed = parseVersion(declared);
    return parsed === null ? null : { ...parsed, manifestPath };
  }
  const parent = dirname(directory);
  return parent === directory ? null : declaredVersion(parent);
}

function readTailwindRange(manifest: unknown): unknown {
  if (typeof manifest !== "object" || manifest === null) return undefined;
  for (const sectionName of DEPENDENCY_FIELDS) {
    const section: unknown = Reflect.get(manifest, sectionName);
    if (typeof section !== "object" || section === null) continue;
    const range: unknown = Reflect.get(section, "tailwindcss");
    if (range !== undefined) return range;
  }
  return undefined;
}

function loadManifest(from: string, specifier: string): unknown {
  try {
    return createRequire(from)(specifier);
  } catch {
    // eslint-disable-next-line @sarj/no-sentinel-return-on-catch -- A folder without this manifest is the normal case while walking upward; null means Tailwind version is unknown.
    return null;
  }
}

function parseVersion(version: unknown): ParsedSemver | null {
  const groups = typeof version === "string" ? SEMVER_RE.exec(version.trim())?.groups : undefined;
  const majorText = groups?.["major"];
  if (majorText === undefined) return null;
  const minorText = groups?.["minor"];
  return {
    major: Number(majorText),
    minor: minorText === undefined ? 0 : Number(minorText),
    hasMinor: minorText !== undefined,
  };
}
