/**
 * @fileoverview is-frontend-source — identify frontend ownership from syntax and package dependencies.
 */

// eslint-disable-next-line @sarj/prefer-node-fs-promises -- Oxlint calls rule visitors synchronously, so the package.json lookup made while linting a file cannot await.
import { existsSync, lstatSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

import type { Context, ESTree } from "../types.js";

type FrontendContext = Pick<Context, "filename" | "sourceCode">;

export const FRONTEND_PACKAGES: ReadonlySet<string> = new Set(["react", "react-dom", "next", "preact", "vue", "svelte", "@angular/core", "solid-js", "@sveltejs/kit", "astro"]);
const FRONTEND_IMPORT = /^(?:react(?:-dom)?|next|preact|vue|svelte|@angular\/core|solid-js|@sveltejs\/kit)(?:\/|$)/u;
const MANIFEST_DEPS = new Map<string, { readonly fingerprint: string; readonly deps: ReadonlySet<string> }>();
const EMPTY_DEPS: ReadonlySet<string> = new Set();


export function isFrontendSource(context: FrontendContext): boolean {
  return /\.[jt]sx$/u.test(context.filename) || frontendModule(context.sourceCode.ast) || declaresPackage(context.filename, FRONTEND_PACKAGES);
}

/** Dependencies declared in the nearest `package.json` above `filename`. */
export function nearestPackageDependencies(filename: string): ReadonlySet<string> {
  let directory = dirname(resolve(filename));
  for (;;) {
    const manifestPath = join(directory, "package.json");
    if (existsSync(manifestPath)) return manifestDependencies(manifestPath);
    const parent = dirname(directory);
    if (parent === directory) return EMPTY_DEPS;
    directory = parent;
  }
}

/** Whether the nearest `package.json` above `filename` depends on any of `packages`. */
export function declaresPackage(filename: string, packages: ReadonlySet<string>): boolean {
  const deps = nearestPackageDependencies(filename);
  for (const name of packages) {
    if (deps.has(name)) return true;
  }
  return false;
}

function manifestDependencies(manifestPath: string): ReadonlySet<string> {
  try {
    const stat = lstatSync(manifestPath);
    const fingerprint = `${stat.size}:${stat.mtimeMs}`;
    const cached = MANIFEST_DEPS.get(manifestPath);
    if (cached?.fingerprint === fingerprint) return cached.deps;
    const manifest: unknown = JSON.parse(readFileSync(manifestPath, "utf8"));
    const deps = new Set<string>();
    if (typeof manifest === "object" && manifest !== null) {
      for (const section of ["dependencies", "devDependencies", "peerDependencies"] as const) {
        const bag = (manifest as Record<string, unknown>)[section];
        if (typeof bag === "object" && bag !== null) {
          for (const name of Object.keys(bag)) deps.add(name);
        }
      }
    }
    MANIFEST_DEPS.set(manifestPath, { fingerprint, deps });
    return deps;
  } catch {
    return new Set();
  }
}

function frontendModule(program: ESTree.Program): boolean {
  return program.body.some(statement =>
    (statement.type === "ExpressionStatement" && (statement.directive === "use client" || statement.directive === "use server")) ||
    (statement.type === "ImportDeclaration" && FRONTEND_IMPORT.test(statement.source.value)),
  );
}
