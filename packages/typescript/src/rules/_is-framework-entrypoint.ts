/**
 * @fileoverview _is-framework-entrypoint — recognize framework-owned paths and runtime export contracts.
 */
import { readFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";

const HTTP_METHODS: ReadonlySet<string> = new Set(["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]);
const NEXT_COMPONENT = /^(?:src\/)?app\/(?:.*\/)?(?:page|layout|loading|not-found|template|error|global-error|default|forbidden|unauthorized)\.[jt]sx?$/u;
const NEXT_METADATA = /^(?:src\/)?app\/(?:.*\/)?(?:(?:opengraph-image|twitter-image|icon|apple-icon)\.[jt]sx?|(?:robots|sitemap|manifest)\.[jt]s)$/u;
const NEXT_ROUTE = /^(?:src\/)?app\/(?:.*\/)?route\.[jt]s$/u;

export function isFrameworkEntrypoint(filename: string, exportKey: string): boolean {
  const normalized = filename.replaceAll("\\", "/");
  if (!/(?:^|\/)(?:app|pages)\/|(?:^|\/)(?:middleware|proxy|instrumentation)\.[jt]s$/u.test(normalized)) return false;
  const owner = packageOwner(normalized);
  if (owner === null) return false;
  const path = packagePath(owner.root, normalized);
  const entry = { path, exportKey };
  if (declaresFramework(owner.metadata, "next") && isNextEntrypoint(entry)) return true;
  return declaresFramework(owner.metadata, "astro") && isAstroEntrypoint(entry);
}

/** Whether Next renders this file's default export as part of an App Router route. */
export function isNextAppComponent(filename: string): boolean {
  const normalized = filename.replaceAll("\\", "/");
  if (!/(?:^|\/)app\//u.test(normalized)) return false;
  const owner = packageOwner(normalized);
  return owner !== null && declaresFramework(owner.metadata, "next") && isNextComponentPath(packagePath(owner.root, normalized));
}

function packagePath(root: string, filename: string): string {
  return relative(root, filename).replaceAll("\\", "/");
}

function isPrivateAppPath(path: string): boolean {
  return /^(?:src\/)?app\/(?:.*\/)?_[^/]+\//u.test(path);
}

function isNextComponentPath(path: string): boolean {
  return NEXT_COMPONENT.test(path) && !isPrivateAppPath(path);
}

interface RuntimeExport {
  readonly path: string;
  readonly exportKey: string;
}

function isNextEntrypoint({ path, exportKey }: RuntimeExport): boolean {
  const privateAppFolder = isPrivateAppPath(path);
  if (!privateAppFolder && (NEXT_COMPONENT.test(path) || NEXT_METADATA.test(path)) && exportKey === "default" || !privateAppFolder && NEXT_ROUTE.test(path) && HTTP_METHODS.has(exportKey) || /^(?:src\/)?pages\/.*\.[jt]sx?$/u.test(path) && exportKey === "default") return true;
  if (/^(?:src\/)?instrumentation\.[jt]s$/u.test(path)) {
    return exportKey === "register" || exportKey === "onRequestError";
  }
  const middleware = /^(?:src\/)?(middleware|proxy)\.[jt]s$/u.exec(path);
  return middleware !== null && (exportKey === "default" || exportKey === middleware[1]);
}

function isAstroEntrypoint({ path, exportKey }: RuntimeExport): boolean {
  return (
    // Astro pages implicitly export their rendered component, including when only a routing hook is explicit.
    /^src\/pages\/.*\.astro$/u.test(path) ||
    (/^src\/pages\/.*\.[jt]s$/u.test(path) && (HTTP_METHODS.has(exportKey) || exportKey === "ALL")) ||
    (/^src\/middleware\.[jt]s$/u.test(path) && exportKey === "onRequest")
  );
}

function packageOwner(filename: string): { root: string; metadata: unknown } | null {
  let root = dirname(filename);
  while (true) {
    try {
      return { root, metadata: JSON.parse(readFileSync(join(root, "package.json"), "utf8")) as unknown };
    } catch (error: unknown) {
      if (typeof error !== "object" || error === null || !("code" in error) || error.code !== "ENOENT") return null;
    }
    const parent = dirname(root);
    if (parent === root) return null;
    root = parent;
  }
}

function declaresFramework(metadata: unknown, name: string): boolean {
  if (typeof metadata !== "object" || metadata === null) return false;
  for (const section of ["dependencies", "devDependencies", "peerDependencies", "optionalDependencies"]) {
    const dependencies: unknown = Reflect.get(metadata, section);
    if (typeof dependencies === "object" && dependencies !== null && typeof Reflect.get(dependencies, name) === "string") return true;
  }
  return false;
}
