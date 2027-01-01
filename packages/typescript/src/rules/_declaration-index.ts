/** @fileoverview _declaration-index — find the source files that declare a name by reading text, so only likely ones are parsed. */

import { type Dirent, existsSync, readdirSync } from "node:fs";
import { join } from "node:path";

import { isGeneratedFile } from "../utils/paths.js";
import { readSmallFile } from "./_shadcn-project.js";

export const DECLARATION_FILE = /\.d\.[cm]?tsx?$/u;
const TEST_BASENAME = /(?:[.\-_](?:test|spec|e2e)|\.integration)\.[cm]?[jt]sx?$/u;
const GENERATED_BASENAME = /\.(?:gen|generated)\.[cm]?[jt]sx?$/iu;
const SKIPPED_DIRECTORY = /^(?:node_modules|dist|build|coverage|out|tests?|__tests__|__mocks__|fixtures|__fixtures__|__testfixtures__|e2e|integration|__pycache__|\.\w.*)$/u;
const GENERATED_DIRECTORY = /^(?:generated|__generated__|openapi-gen|vendor|vendored|third[-_]?party)$/iu;
export const SOURCE_FILE = /\.[cm]?tsx?$/u;
const LAZY_QUERY_LIMIT = 48;

interface SourceEntry {
  readonly path: string;
  readonly text: string;
  readonly hasUnicodeEscape: boolean;
  generated: boolean | null;
}

/** How one rule finds the declarations it compares by reading text only. */
interface DeclarationScan {
  /** Whether `text` may declare a name it contains as `kind`; null to index every declaration at once. */
  readonly mayDeclare: ((text: string, kind: string) => boolean) | null;
  readonly eachDeclaration: (text: string, record: (kind: string, name: string) => void) => void;
  /** Whether folders with their own package.json belong to the root. */
  readonly nestedPackages: boolean;
}

export interface DeclarationIndex<Parsed> {
  readonly root: string;
  readonly scan: DeclarationScan;
  readonly pathsByKindName: Map<string, readonly string[]>;
  readonly textByPath: Map<string, string>;
  readonly parsed: Map<string, Parsed>;
  entries: readonly SourceEntry[] | null;
  indexed: boolean;
  lazyQueries: number;
}

export function lineOf(text: string, offset: number): number {
  return text.slice(0, offset).split("\n").length;
}

/** An index of the files under `root`; candidate files are scanned on demand and promoted for large runs. */
export function declarationIndex<Parsed>(root: string, scan: DeclarationScan): DeclarationIndex<Parsed> {
  const files: string[] = [];
  collectSourceFiles(root, { inGraphql: false, nestedPackages: scan.nestedPackages }, files);
  const entries: SourceEntry[] = [];
  for (const path of files) {
    const text = readSmallFile(path);
    if (text !== null) {
      entries.push({ path, text, hasUnicodeEscape: text.includes("\\u"), generated: null });
    }
  }
  return {
    root,
    scan,
    pathsByKindName: new Map(),
    textByPath: new Map(),
    parsed: new Map(),
    entries,
    indexed: false,
    lazyQueries: 0,
  };
}

/** The parsed form of `path`, or undefined when its text already rules a copy out. */
export function parsedCandidate<Parsed>(
  index: DeclarationIndex<Parsed>,
  path: string,
  mayContain: (text: string) => boolean,
  parse: (path: string, text: string) => Parsed,
): Parsed | undefined {
  const cached = index.parsed.get(path);
  if (cached !== undefined) return cached;
  const text = index.textByPath.get(path) ?? readSmallFile(path);
  if (text === null || !mayContain(text)) return undefined;
  const parsed = parse(path, text);
  index.parsed.set(path, parsed);
  return parsed;
}

export function candidatePaths<Parsed>(index: DeclarationIndex<Parsed>, kind: string, name: string): readonly string[] {
  const key = `${kind}:${name}`;
  const cached = index.pathsByKindName.get(key);
  if (cached !== undefined) return cached;
  if (index.indexed) return [];
  const { mayDeclare } = index.scan;
  if (mayDeclare === null || index.lazyQueries >= LAZY_QUERY_LIMIT) {
    buildFullIndex(index);
    return index.pathsByKindName.get(key) ?? [];
  }
  index.lazyQueries += 1;
  const matches: string[] = [];
  for (const entry of index.entries ?? []) {
    if (!entry.hasUnicodeEscape && !entry.text.includes(name) || !mayDeclare(entry.text, kind) || isGeneratedEntry(index.root, entry)) continue;
    matches.push(entry.path);
    if (!index.textByPath.has(entry.path)) index.textByPath.set(entry.path, entry.text);
  }
  index.pathsByKindName.set(key, matches);
  return matches;
}

function buildFullIndex<Parsed>(index: DeclarationIndex<Parsed>): void {
  const pathsByKindName = new Map<string, string[]>();
  const allTexts = new Map<string, string>();
  for (const entry of index.entries ?? []) {
    if (isGeneratedEntry(index.root, entry)) continue;
    index.scan.eachDeclaration(entry.text, (kind, name) => {
      recordNamedPath(pathsByKindName, { key: `${kind}:${name}`, path: entry.path });
      allTexts.set(entry.path, entry.text);
    });
  }
  index.pathsByKindName.clear();
  for (const [key, paths] of pathsByKindName) {
    index.pathsByKindName.set(key, paths);
    if (paths.length < 2) continue;
    for (const path of paths) {
      if (!index.textByPath.has(path)) {
        const text = allTexts.get(path);
        if (text !== undefined) index.textByPath.set(path, text);
      }
    }
  }
  index.entries = null;
  index.indexed = true;
}

function isGeneratedEntry(root: string, entry: SourceEntry): boolean {
  if (entry.generated === null) {
    entry.generated = isGeneratedFile({ filename: entry.path, cwd: root }, entry.text);
  }
  return entry.generated;
}

function recordNamedPath(pathsByKindName: Map<string, string[]>, entry: { readonly key: string; readonly path: string }): void {
  const paths = pathsByKindName.get(entry.key);
  if (paths === undefined) pathsByKindName.set(entry.key, [entry.path]);
  else if (paths.at(-1) !== entry.path) paths.push(entry.path);
}

/** Non-test, non-declaration TypeScript files under `directory`. */
function collectSourceFiles(directory: string, scope: { readonly inGraphql: boolean; readonly nestedPackages: boolean }, files: string[]): void {
  const { nestedPackages } = scope;
  let entries: Dirent[];
  try {
    entries = readdirSync(directory, { withFileTypes: true });
  } catch {
    return; // Such as a database volume owned by a container: it holds no source the package can import.
  }
  for (const entry of entries) {
    const name = entry.name;
    if (entry.isDirectory()) {
      if (SKIPPED_DIRECTORY.test(name) || GENERATED_DIRECTORY.test(name) ||
        (scope.inGraphql && name.toLowerCase() === "types")) continue;
      const child = join(directory, name);
      if (!nestedPackages && existsSync(join(child, "package.json"))) continue;
      collectSourceFiles(child, { inGraphql: name.toLowerCase() === "graphql", nestedPackages }, files);
    } else if (entry.isFile()) {
      const last = name.charCodeAt(name.length - 1);
      if ((last === 115 || last === 120) && SOURCE_FILE.test(name) && !DECLARATION_FILE.test(name) &&
        !TEST_BASENAME.test(name) && !GENERATED_BASENAME.test(name)) {
        files.push(join(directory, name));
      }
    }
  }
}
