/** @fileoverview _can-import — whether one package of a repository can import from another. */

import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { parse as parseJsonc } from "jsonc-parser/lib/esm/main.js";

import { findPackageRoot, isWithin, readSmallRegularFile } from "./_shadcn-project.js";

interface Manifest {
  readonly name?: unknown;
  readonly private?: unknown;
  readonly exports?: unknown;
  readonly main?: unknown;
  readonly module?: unknown;
  readonly types?: unknown;
  readonly typings?: unknown;
  readonly workspaces?: unknown;
  readonly dependencies?: unknown;
  readonly devDependencies?: unknown;
  readonly peerDependencies?: unknown;
}

const packages = new Map<string, string | null>();
const workspaces = new Map<string, string | null>();
const manifests = new Map<string, Manifest>();

/** Two files of one package, of one workspace where at least one exposes an entry point, or of packages where one manifest lists the other. */
export function canImport(files: { readonly from: string; readonly to: string }): boolean {
  const own = packageOf(dirname(files.from));
  const other = packageOf(dirname(files.to));
  if (own === other || own === null || other === null) return true;
  const ownManifest = manifest(own);
  const otherManifest = manifest(other);
  if (lists(ownManifest, otherManifest) || lists(otherManifest, ownManifest)) return true;
  const workspace = workspaceOf(own);
  return workspace !== null && isWithin(workspace, other) &&
    (exposesEntryPoint(ownManifest) || exposesEntryPoint(otherManifest));
}

// Sibling `"private": true` apps without entry points cannot import each other even inside one workspace.
function exposesEntryPoint(pkg: Manifest): boolean {
  return pkg.private !== true || hasEntry(pkg.exports) || hasEntry(pkg.main) ||
    hasEntry(pkg.module) || hasEntry(pkg.types) || hasEntry(pkg.typings);
}

function hasEntry(value: unknown): boolean {
  return value != null && value !== "";
}

function packageOf(directory: string): string | null {
  let root = packages.get(directory);
  if (root === undefined) {
    root = findPackageRoot(directory);
    packages.set(directory, root);
  }
  return root;
}

function workspaceOf(directory: string): string | null {
  const known = workspaces.get(directory);
  if (known !== undefined) return known;
  const parent = dirname(directory);
  const outer = parent === directory ? null : workspaceOf(parent);
  const root = existsSync(join(directory, "pnpm-workspace.yaml")) || manifest(directory).workspaces !== undefined ? directory : outer;
  workspaces.set(directory, root);
  return root;
}

function lists(consumer: Manifest, { name }: Manifest): boolean {
  return typeof name === "string" && [consumer.dependencies, consumer.devDependencies, consumer.peerDependencies]
    .some((list) => typeof list === "object" && list !== null && Object.hasOwn(list, name));
}

function manifest(directory: string): Manifest {
  let value = manifests.get(directory);
  if (value === undefined) {
    const parsed: unknown = parseJsonc(readSmallRegularFile(join(directory, "package.json")) ?? "{}");
    value = typeof parsed === "object" && parsed !== null ? parsed : {};
    manifests.set(directory, value);
  }
  return value;
}
