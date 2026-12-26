/** @fileoverview may-turn-off-clear-mocks — whether the Vitest configuration above a test file may stop `clearMocks`. */

// eslint-disable-next-line @sarj/prefer-node-fs-promises -- Oxlint calls a rule synchronously, so it cannot await a read.
import { readdirSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";

const ANSWER_BY_DIRECTORY = new Map<string, boolean>();
const CONFIG_FILE = /^(?:vite|vitest)\b.*\.[cm]?[jt]s$|^package\.json$/u;
// Also `--no-clearMocks` and `--clear-mocks=false` in a script; every value but a plain `true` counts.
const CHANGES_CLEAR_MOCKS = /clear-?mocks\b(?!["']?\s*[:=]\s*true\b)/iu;
// An alias or a list of tests also names files, but their text sets no option.
const IMPORTED_FILE = /\b(?:from|import|require|extends)\b["']?[\s(:[]*["'`](?<path>\.{1,2}\/[^"'`\s]+)["'`]/gu;
const CODE_EXTENSION = /\.[cm]?[jt]s$/u;
const CODE_EXTENSIONS = [".ts", ".mts", ".cts", ".js", ".mjs", ".cjs"] as const;

/** Looks in every folder up to the root, because a workspace can set the option for all its projects. */
export function mayTurnOffClearMocks(filename: string): boolean {
  const directory = dirname(filename);
  const known = ANSWER_BY_DIRECTORY.get(directory);
  if (known !== undefined) return known;
  const answer = configFiles(directory).some((path) => changesClearMocks(path, new Set())) ||
    dirname(directory) !== directory && mayTurnOffClearMocks(directory);
  ANSWER_BY_DIRECTORY.set(directory, answer);
  return answer;
}

/** Follows the relative files that a configuration imports or extends. */
function changesClearMocks(path: string, seen: Set<string>): boolean {
  if (seen.has(path)) return false;
  seen.add(path);
  const text = readText(path);
  if (text === null) return false;
  if (CHANGES_CLEAR_MOCKS.test(text)) return true;
  return CODE_EXTENSION.test(path) && [...text.matchAll(IMPORTED_FILE)].some(({ groups }) =>
    groups?.["path"] !== undefined && candidates(resolve(dirname(path), groups["path"])).some((file) => changesClearMocks(file, seen)));
}

/** `./shared.js` can stand for `shared.ts`, and `./shared` for either. */
function candidates(path: string): readonly string[] {
  const stem = path.replace(CODE_EXTENSION, "");
  return CODE_EXTENSIONS.map((extension) => stem + extension);
}

function configFiles(directory: string): readonly string[] {
  try {
    return readdirSync(directory).filter((name) => CONFIG_FILE.test(name)).map((name) => resolve(directory, name));
  } catch {
    // eslint-disable-next-line @sarj/no-sentinel-return-on-catch -- A folder that cannot be listed, such as one of an unsaved file, holds no configuration.
    return [];
  }
}

function readText(path: string): string | null {
  try {
    return readFileSync(path, "utf8");
  } catch {
    // eslint-disable-next-line @sarj/no-sentinel-return-on-catch -- Most candidate names of an imported file do not exist.
    return null;
  }
}
