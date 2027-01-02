/** @fileoverview _package-modules — find a module-level value that another module of the same package declares again. */

import { dirname, relative } from "node:path";

import type { Context, Node } from "../types.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  candidatePaths,
  DECLARATION_FILE,
  type DeclarationIndex,
  declarationIndex,
  lineOf,
  parsedCandidate,
  SOURCE_FILE,
} from "./_declaration-index.js";
import { type ModuleBindings, moduleBindings, sameCode } from "./_module-bindings.js";
import { findPackageRoot, parseModuleSource } from "./_shadcn-project.js";

/** A formatted module starts its own declarations at the line start, unlike those inside a function. */
const DECLARED_NAME = /^(?:export\s+)?(?:default\s+)?(?:(?:async\s+)?function\b[\s*]*|const\s+)([A-Za-z_$][\w$]*)/gmu;
const STORY_OPTIONS = ["storyTree"] as const;

export type PackageIndex = DeclarationIndex<ModuleBindings | null>;

interface ModuleLevelValue {
  readonly name: string;
  readonly id: Node;
  readonly node: Node;
}

export interface ModuleCopy {
  readonly path: string;
  readonly line: number;
  readonly exported: boolean;
}

interface CopySearch {
  readonly module: ModuleBindings;
  readonly index: PackageIndex;
  readonly paths: readonly string[];
  /** Whether `text` may hold a copy, decided before it is parsed. */
  readonly mayContain: (text: string) => boolean;
  readonly declared: (peer: ModuleBindings) => ModuleLevelValue | undefined;
  readonly isCalledByFramework: (path: string, exports: readonly string[]) => boolean;
}

const indexes = new Map<string, PackageIndex>();
const packageRoots = new Map<string, string | null>();

export function packageRootOf(filename: string): string | null {
  const directory = dirname(filename);
  let root = packageRoots.get(directory);
  if (root === undefined) {
    root = findPackageRoot(directory);
    packageRoots.set(directory, root);
  }
  return root;
}

export function packageIndex(root: string): PackageIndex {
  let index = indexes.get(root);
  if (index === undefined) {
    index = declarationIndex(root, { mayDeclare: null, eachDeclaration, nestedPackages: false });
    indexes.set(root, index);
  }
  return index;
}

function eachDeclaration(text: string, record: (kind: string, name: string) => void): void {
  for (const [, name] of text.matchAll(DECLARED_NAME)) if (name !== undefined) record("value", name);
}

/** Whether the linted file is TypeScript that other modules of its package can import. */
export function isPackageSource({ cwd, filename, sourceCode }: Context): boolean {
  const file = { filename, cwd };
  return SOURCE_FILE.test(filename) && !DECLARATION_FILE.test(filename) && !isTestFile(file) &&
    !isStoryFile(file, STORY_OPTIONS) && !isGeneratedFile(file, sourceCode.text);
}

/** The other modules of the package that declare `name`. */
export function modulesDeclaring(index: PackageIndex, name: string, path: string): readonly string[] {
  return candidatePaths(index, "value", name)
    .filter((other) => other !== path && !isStoryFile({ filename: other, cwd: index.root }, STORY_OPTIONS));
}

/** The same value in other modules, unless `own` is the one exported copy. */
export function copiesInPackage(own: ModuleLevelValue, search: CopySearch): ModuleCopy[] {
  const { module, index, paths, mayContain, declared, isCalledByFramework } = search;
  const exports = exportedAs(module, own.name);
  if (isCalledByFramework(module.path, exports)) return [];
  const others = paths.flatMap((path): ModuleCopy[] => {
    const peer = parsedCandidate(index, path, mayContain, (file, text) => readModule(file, text, index.root));
    const other = peer == null ? undefined : declared(peer);
    if (peer == null || other === undefined || !sameCode({ node: own.node, module }, { node: other.node, module: peer })) return [];
    const names = exportedAs(peer, own.name);
    return isCalledByFramework(path, names) ? [] : [{ path, line: lineOf(peer.text, other.id.start), exported: names.length > 0 }];
  });
  return exports.length > 0 && others.every((other) => !other.exported) ? [] : others;
}

/** Where the copy to import is, as `path:line`; an exported one comes first. */
export function placeOfCopy(copies: readonly ModuleCopy[], cwd: string): string | null {
  const copy = copies.find((item) => item.exported) ?? copies[0];
  return copy === undefined ? null : `${relative(cwd, copy.path)}:${String(copy.line)}`;
}

function readModule(path: string, text: string, packageRoot: string): ModuleBindings | null {
  const program = parseModuleSource({ path, source: text, options: { lang: path.endsWith("x") ? "tsx" : "ts", preserveParens: false } });
  return program === null ? null : moduleBindings({ path, text, packageRoot, program });
}

function exportedAs(module: ModuleBindings, name: string): string[] {
  return [...module.exports].flatMap(([exported, local]) => local === name ? [exported] : []);
}
