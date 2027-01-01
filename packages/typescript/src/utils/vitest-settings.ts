/** @fileoverview vitest-settings — what the Vitest configuration above a test file, and the files it names, set for its tests. */

// eslint-disable-next-line @sarj/prefer-node-fs-promises -- Oxlint calls a rule synchronously, so it cannot await a read.
import { readdirSync, readFileSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";

import { parsedProjectModule } from "../rules/_shadcn-project.js";
import type { Node } from "../types.js";
import { unwrapExpression } from "./ast.js";
import { getPropertyName, staticString } from "./static-string.js";

interface SettingsFile {
  /** Without comments on lines of their own and aliases; empty for a package.json. */
  readonly text: string;
  readonly names: readonly string[];
}

const FILES = new Map<string, SettingsFile>();
const CONFIG_FILE = /^(?:vite|vitest)(?!.*\.(?:test|spec)\.)(?:\.[\w-]+)*\.[cm]?[jt]s$/u;
const MANIFEST = "package.json";
const COMMENT_LINE = /^(?!.*\*\/[ \t]*\S)[ \t]*(?:\/\/|\/?\*).*$/gmu;
const ALIASES = /\balias["']?\s*:\s*(?:\{[^}]*\}|\[[^\]]*\])/gu;
/** Every value but a plain `true` counts, also a shorthand or a computed one. */
const CHANGES_CLEAR_MOCKS = /\bclearMocks\b(?!["']?\s*[:=]\s*true[ \t]*(?:[,;}\r\n/]|$))/u;
/** The same for a plain `false`, but not `save.mockReset()`, which resets one mock. */
const GIVES_BACK_SPIES = /\b(?:restoreMocks|mockReset)\b(?!\s*\(|["']?\s*[:=]\s*false[ \t]*(?:[,;}\r\n/]|$))|\b(?:restore|reset)AllMocks\b/u;
/** A top-level hook that runs once per file, if its layout proves where it ends: each line between the braces is indented. */
const ONCE_PER_FILE_HOOK = /^(?:before|after)All\((?:async )?\(\) => \{\r?\n(?:(?:[ \t].*)?\r?\n)*\}\);?$/gmu;
/** An import, `extends`, a project or a setup file; Vitest also takes `test/setup.ts` without a dot. */
const RELATIVE_PATH = /["'`](?<path>\.{1,2}(?:\/[^"'`\s]*)?|[^"'`\s*:]+\.[cm]?[jt]sx?)["'`]/gu;
const CONFIG_OPTION = /\bvitest\b(?:\\.|[^"&|;\\])*?\s(?:--config[=\s]+|-c[=\s]*)(?:\\?["'])?(?<path>[^\s"'\\]+)/gu;
const CODE_EXTENSION = /\.[cm]?[jt]sx?$/u;
const CODE_EXTENSIONS = [".ts", ".mts", ".cts", ".tsx", ".js", ".mjs", ".cjs", ".jsx"] as const;

export const mayTurnOffClearMocks = settingsSearch((text) => CHANGES_CLEAR_MOCKS.test(text));

/** Whether Vitest may restore or reset every spy between two tests. */
export const mayGiveBackSpies = settingsSearch((text) => GIVES_BACK_SPIES.test(text.replace(ONCE_PER_FILE_HOOK, "")));

/** Looks in every folder up to the root, because a workspace can set the option for all its projects. */
function settingsSearch(matches: (text: string) => boolean): (filename: string) => boolean {
  const answers = new Map<string, boolean>();
  return function search(filename): boolean {
    const directory = dirname(filename);
    const known = answers.get(directory);
    if (known !== undefined) return known;
    const answer = someSettingsFile(configFiles(directory), matches) || dirname(directory) !== directory && search(directory);
    answers.set(directory, answer);
    return answer;
  };
}

/** Reads these files and the files that they name by a relative path. */
function someSettingsFile(paths: readonly string[], matches: (text: string) => boolean): boolean {
  const found = new Set(paths);
  for (const path of found) {
    const { text, names } = settingsFile(path);
    if (matches(text)) return true;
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
    text: isManifest ? "" : text,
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

const ENV_MENTION = /(?<!\b(?:process|import\.meta)\.)\benv\b/gu;
/** Writes that may replace the settings after the object. */
const CHANGES_TEST = /\bObject\.assign\(|\btest["'\]]*\s*(?:\|\||&&|\?\?)?=(?![=>])/u;
const NO_ENV: ReadonlyMap<string, string> = new Map();
const TEST_ENV = new Map<string, ReadonlyMap<string, string>>();

/** The plain strings that `test.env` of the Vitest configuration in charge of this file surely sets; empty when unsure. */
export function configuredTestEnv(filename: string): ReadonlyMap<string, string> {
  const directory = dirname(filename);
  let env = TEST_ENV.get(directory);
  if (env === undefined) {
    const path = closestConfig(directory);
    env = path === null ? NO_ENV : testEnv(path);
    TEST_ENV.set(directory, env);
  }
  return env;
}

/** The only configuration file of the closest package; null when a script names another one. */
function closestConfig(directory: string): string | null {
  const files = configFiles(directory);
  const manifest = files.find((path) => path.endsWith(MANIFEST));
  if (manifest !== undefined && settingsFile(manifest).names.length > 0 || files.some((path) => basename(path).startsWith("vitest.workspace."))) return null;
  const configs = ["vitest.config.", "vite.config."].map((prefix) => files.filter((path) => basename(path).startsWith(prefix))).find(({ length }) => length > 0);
  if (configs !== undefined) {
    const [only, extra] = configs;
    return only !== undefined && extra === undefined ? only : null;
  }
  return manifest !== undefined || dirname(directory) === directory ? null : closestConfig(dirname(directory));
}

function testEnv(path: string): ReadonlyMap<string, string> {
  // A second mention can be a project's own `env` or a later write to this one.
  const { text } = settingsFile(path);
  if (text.match(ENV_MENTION)?.length !== 1 || CHANGES_TEST.test(text)) return NO_ENV;
  const test = plainProperties(plainProperties(exportedConfig(parsedProjectModule(path)?.body ?? []))?.get("test"));
  const projects = test?.get("projects");
  if (projects !== undefined && (projects.type !== "ArrayExpression" || !projects.elements.every(inheritsSettings))) return NO_ENV;
  const env = plainProperties(test?.get("env"));
  return new Map([...env ?? []].flatMap(([name, node]) => {
    const value = staticString(node);
    return value === null ? [] : [[name, value] as const];
  }));
}

function inheritsSettings(project: Node | null): boolean {
  const properties = plainProperties(project ?? undefined);
  const inherits = properties?.get("extends");
  const test = properties?.get("test");
  return inherits?.type === "Literal" && inherits.value === true && (test === undefined || plainProperties(test) !== null);
}

/** The object behind `export default`, through one constant and `defineConfig`. */
function exportedConfig(statements: readonly Node[]): Node | undefined {
  const exported = statements.find((statement) => statement.type === "ExportDefaultDeclaration")?.declaration;
  if (exported === undefined) return undefined;
  const constants = statements.flatMap((statement) => statement.type === "VariableDeclaration" && statement.kind === "const" ? statement.declarations : []);
  const config = exported.type === "Identifier"
    ? constants.find(({ id }) => id.type === "Identifier" && id.name === exported.name)?.init ?? exported : exported;
  const call = unwrapExpression(config);
  return call.type === "CallExpression" && call.callee.type === "Identifier" && call.callee.name === "defineConfig" ? call.arguments[0] : call;
}

/** The properties of an object literal by name; null for anything else, or when a spread or computed key may set more. */
function plainProperties(node: Node | undefined): ReadonlyMap<string, Node> | null {
  const object = node === undefined ? undefined : unwrapExpression(node);
  if (object?.type !== "ObjectExpression") return null;
  const properties = new Map<string, Node>();
  for (const property of object.properties) {
    const name = property.type === "Property" && !property.computed ? getPropertyName(property) : null;
    if (property.type !== "Property" || name === null) return null;
    properties.set(name, property.value);
  }
  return properties;
}
