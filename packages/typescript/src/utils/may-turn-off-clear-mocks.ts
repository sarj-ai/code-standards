/** @fileoverview may-turn-off-clear-mocks — whether the Vitest configuration above a test file may stop `clearMocks`. */

// eslint-disable-next-line @sarj/prefer-node-fs-promises -- Oxlint calls a rule synchronously, so it cannot await a read.
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

interface SettingsFile {
  readonly changes: boolean;
  readonly names: readonly string[];
}

const ANSWER_BY_DIRECTORY = new Map<string, boolean>();
const FILES = new Map<string, SettingsFile>();
const CONFIG_FILE = /^(?:vite|vitest)(?!.*\.(?:test|spec)\.)(?:\.[\w-]+)*\.[cm]?[jt]s$/u;
const MANIFEST = "package.json";
const COMMENT_LINE = /^(?!.*\*\/[ \t]*\S)[ \t]*(?:\/\/|\/?\*).*$/gmu;
const ALIASES = /\balias["']?\s*:\s*(?:\{[^}]*\}|\[[^\]]*\])/gu;
/** Every value but a plain `true` counts, also a shorthand or a computed one. */
const CHANGES_CLEAR_MOCKS = /\bclearMocks\b(?!["']?\s*[:=]\s*true[ \t]*(?:[,;}\r\n/]|$))/u;
/** An import, `extends`, a project or a setup file; Vitest also takes `test/setup.ts` without a dot. */
const RELATIVE_PATH = /["'`](?<path>\.{1,2}(?:\/[^"'`\s]*)?|[^"'`\s*:]+\.[cm]?[jt]sx?)["'`]/gu;
const CONFIG_OPTION = /\bvitest\b(?:\\.|[^"&|;\\])*?\s(?:--config[=\s]+|-c[=\s]*)(?:\\?["'])?(?<path>[^\s"'\\]+)/gu;
const CODE_EXTENSION = /\.[cm]?[jt]sx?$/u;
const CODE_EXTENSIONS = [".ts", ".mts", ".cts", ".tsx", ".js", ".mjs", ".cjs", ".jsx"] as const;

/** Looks in every folder up to the root, because a workspace can set the option for all its projects. */
export function mayTurnOffClearMocks(filename: string): boolean {
  const directory = dirname(filename);
  const known = ANSWER_BY_DIRECTORY.get(directory);
  if (known !== undefined) return known;
  const answer = changesClearMocks(configFiles(directory)) || dirname(directory) !== directory && mayTurnOffClearMocks(directory);
  ANSWER_BY_DIRECTORY.set(directory, answer);
  return answer;
}

/** Reads these files and the files that they name by a relative path. */
function changesClearMocks(paths: readonly string[]): boolean {
  const found = new Set(paths);
  for (const path of found) {
    const { changes, names } = settingsFile(path);
    if (changes) return true;
    for (const name of names) found.add(name);
  }
  return false;
}

function settingsFile(path: string): SettingsFile {
  const known = FILES.get(path);
  if (known !== undefined) return known;
  const file = readSettingsFile(path);
  FILES.set(path, file);
  return file;
}

function readSettingsFile(path: string): SettingsFile {
  const text = readText(path)?.replace(COMMENT_LINE, "").replace(ALIASES, "") ?? "";
  const isManifest = path.endsWith(MANIFEST);
  const folder = dirname(path);
  const names = [...text.matchAll(isManifest ? CONFIG_OPTION : RELATIVE_PATH)].flatMap(({ groups }) => groups?.["path"] ?? []);
  return {
    changes: !isManifest && CHANGES_CLEAR_MOCKS.test(text),
    names: [...new Set(names)].flatMap((name) => candidates(name.startsWith("/") ? join(folder, name) : resolve(folder, name))),
  };
}

/** `./shared.js` can stand for `shared.ts`, and `./shared` for either or for a folder with an index. */
function candidates(path: string): readonly string[] {
  const stem = path.replace(CODE_EXTENSION, "");
  return [path, ...CODE_EXTENSIONS.flatMap((extension) => [stem + extension, join(path, `index${extension}`)])];
}

function configFiles(directory: string): readonly string[] {
  try {
    return readdirSync(directory).filter((name) => name === MANIFEST || CONFIG_FILE.test(name)).map((name) => join(directory, name));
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
