// Run against the selected Git index without changing the consumer worktree.
import { execFile, execFileSync } from "node:child_process";
// eslint-disable-next-line @sarj/prefer-node-fs-promises -- This short-lived adapter performs a bounded synchronous scan and then exits.
import { existsSync, mkdirSync, symlinkSync } from "node:fs";
import { dirname, isAbsolute, join, posix, relative, resolve, sep } from "node:path";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

const CHECKOUT_EXTENSION = /\.(?:[cm]?[jt]sx?|json|css|scss|less|html?|astro|mdx|vue|svelte)$/i;
const CHECKOUT_BASENAME =
  /^(?:\.gitignore|package\.json|project\.json|pnpm-workspace\.ya?ml|nx\.json|components\.json|app\.json|gradle\.properties|tsconfig[^/]*\.json|jsconfig[^/]*\.json|(?:next|babel|vite|vitest|rsbuild|rspack|app|doctor|eslint|oxlint|astro)\.config\.[cm]?[jt]s|\.babelrc(?:\.[cm]?js|\.json)?|babel\.config\.json)$/i;
const EXECUTABLE_CONFIG = /\.[cm]?[jt]s$/i;
const OPAQUE_IDENTIFIERS = new Set([
  "eval",
  "Function",
  "globalThis",
  "__dirname",
  "__filename",
  "process",
]);
const STATIC_IMPORT_NODE_TYPES = new Set([
  "ImportDeclaration",
  "ExportNamedDeclaration",
  "ExportAllDeclaration",
]);
const RESOLVE_SUFFIXES = [
  "",
  ".ts",
  ".mts",
  ".cts",
  ".js",
  ".mjs",
  ".cjs",
  ".json",
  "/index.ts",
  "/index.mts",
  "/index.js",
  "/index.mjs",
  "/index.cjs",
  "/index.json",
];

export async function stagedRequest(request, temporary, options = {}) {
  const original = request.repositoryRoot;
  const snapshot = join(temporary, "index");
  const [gitDirResult, lsResult] = await Promise.all([
    execFileAsync("git", ["rev-parse", "--absolute-git-dir"], {
      cwd: original,
      encoding: "utf8",
    }),
    execFileAsync("git", ["ls-files", "-s", "-z"], {
      cwd: original,
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
    }),
  ]);
  const gitDirectory = gitDirResult.stdout.trim();
  const indexEntries = parseIndexEntries(lsResult.stdout);
  const kept = planCheckout(original, request, indexEntries, options);
  if (kept === null) {
    await execFileAsync(
      "git",
      ["-c", "checkout.workers=4", "checkout-index", "--all", `--prefix=${snapshot}/`],
      { cwd: original, maxBuffer: 16 * 1024 * 1024 },
    );
  } else if (kept.length > 0) {
    await new Promise((resolvePromise, rejectPromise) => {
      const child = execFile(
        "git",
        ["-c", "checkout.workers=4", "checkout-index", "--stdin", "-z", `--prefix=${snapshot}/`],
        { cwd: original, maxBuffer: 64 * 1024 * 1024 },
        (error) => {
          if (error) rejectPromise(error);
          else resolvePromise();
        },
      );
      child.stdin.end(`${kept.join("\0")}\0`);
    });
  } else {
    mkdirSync(snapshot, { recursive: true });
  }
  return finalizeSnapshot(request, original, snapshot, gitDirectory, indexEntries);
}

function parseIndexEntries(output) {
  const entries = [];
  for (const record of output.split("\0")) {
    if (!record) continue;
    const tab = record.indexOf("\t");
    if (tab === -1) continue;
    const header = record.slice(0, tab).split(" ");
    const relPath = record.slice(tab + 1);
    if (header.length >= 3) {
      entries.push({ mode: header[0], oid: header[1], stage: header[2], path: relPath });
    }
  }
  return entries;
}

function planCheckout(original, request, indexEntries, options) {
  if (indexEntries.some((entry) => entry.stage !== "0")) return null;
  const indexByPath = new Map(indexEntries.map((entry) => [entry.path, entry]));
  const configPlan = configCheckoutPaths(request, original, indexByPath, options?.parser);
  const selectedProjects = options?.selectedProjects;
  if (configPlan.fullCheckout || !selectedProjects) return null;
  const excludedGlobal = (request.excludedDirectories ?? [])
    .map((dir) => normalizeRelPath(original, dir))
    .filter((value) => value !== null);
  const selectedScopes = selectedProjects
    .map((project) => ({
      root: normalizeRelPath(original, project.root),
      excluded: project.excluded
        .map((dir) => normalizeRelPath(original, dir))
        .filter((value) => value !== null),
    }))
    .filter((scope) => scope.root !== null);
  const requestedRelPaths = [...request.paths, ...(request.metadataPaths ?? [])]
    .map((path) => normalizeRelPath(original, path))
    .filter((value) => value !== null);

  const kept = [];
  for (const entry of indexEntries) {
    if (
      entry.mode === "120000" ||
      configPlan.paths.has(entry.path) ||
      inSelectedProject(entry.path, selectedScopes, excludedGlobal) ||
      isRelevantCheckoutPath(entry.path) ||
      requestedRelPaths.some((prefix) => pathWithin(entry.path, prefix))
    ) {
      kept.push(entry.path);
    }
  }
  return kept.length === indexEntries.length ? null : kept;
}

function configCheckoutPaths(request, original, indexByPath, parser) {
  const relConfig = normalizeRelPath(original, request.config);
  if (!relConfig) return { fullCheckout: false, paths: new Set() };
  if (!indexByPath.has(relConfig)) return { fullCheckout: true, paths: new Set() };
  if (relConfig.endsWith(".json")) return { fullCheckout: false, paths: new Set([relConfig]) };
  if (!parser || !EXECUTABLE_CONFIG.test(relConfig))
    return { fullCheckout: true, paths: new Set() };
  return collectConfigDependencies(relConfig, original, indexByPath, parser);
}

function collectConfigDependencies(entryConfig, original, indexByPath, parser) {
  const visited = new Set([entryConfig]);
  const queue = [entryConfig];
  while (queue.length) {
    const current = queue.pop();
    if (current.endsWith(".json")) continue;
    const dependencies = resolveConfigImports(current, original, indexByPath, parser);
    if (dependencies === null) return { fullCheckout: true, paths: new Set() };
    for (const resolved of dependencies) {
      if (!visited.has(resolved)) {
        visited.add(resolved);
        queue.push(resolved);
      }
    }
  }
  return { fullCheckout: false, paths: visited };
}

function resolveConfigImports(current, original, indexByPath, parser) {
  const entry = indexByPath.get(current);
  if (!entry) return null;
  const parsed = parser.parseSync(current, readIndexBlob(original, entry.oid));
  if (parsed.errors.length) return null;
  const { opaque, relativeImports } = inspectConfigAst(parsed.program, parser.visitorKeys);
  if (opaque) return null;
  const resolvedPaths = [];
  for (const specifier of relativeImports) {
    const resolved = resolveIndexImport(current, specifier, indexByPath);
    if (!resolved) return null;
    resolvedPaths.push(resolved);
  }
  return resolvedPaths;
}

function readIndexBlob(repositoryRoot, oid) {
  return execFileSync("git", ["cat-file", "blob", oid], {
    cwd: repositoryRoot,
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
  });
}

function resolveIndexImport(fromPath, specifier, indexByPath) {
  const base = posix.normalize(posix.join(posix.dirname(fromPath), specifier));
  if (base.startsWith("..")) return null;
  for (const suffix of RESOLVE_SUFFIXES) {
    const candidate = base + suffix;
    if (indexByPath.has(candidate)) return candidate;
  }
  return null;
}

function inspectConfigAst(program, visitorKeys) {
  const relativeImports = [];
  const stack = [program];
  while (stack.length) {
    const node = stack.pop();
    // eslint-disable-next-line @sarj/no-runtime-typeof -- Oxc AST nodes are raw dynamic structures traversed via visitorKeys.
    if (!node || typeof node !== "object") continue;
    if (inspectAstNode(node, relativeImports)) return { opaque: true, relativeImports };
    pushAstChildren(node, visitorKeys, stack);
  }
  return { opaque: false, relativeImports };
}

function inspectAstNode(node, relativeImports) {
  if (node.type === "ImportExpression" || node.type === "MetaProperty") return true;
  if (node.type === "Identifier") return OPAQUE_IDENTIFIERS.has(node.name);
  if (STATIC_IMPORT_NODE_TYPES.has(node.type) && node.source?.type === "Literal") {
    return recordImportSpecifier(node.source.value, relativeImports);
  }
  if (
    node.type === "CallExpression" &&
    node.callee?.type === "Identifier" &&
    node.callee.name === "require"
  ) {
    const arg = node.arguments?.[0];
    if (node.arguments?.length !== 1 || arg?.type !== "Literal") return true;
    return recordImportSpecifier(arg.value, relativeImports);
  }
  return false;
}

function recordImportSpecifier(value, relativeImports) {
  // eslint-disable-next-line @sarj/no-runtime-typeof -- Oxc literal values are raw parser unions; only relative module specifiers can be statically verified in the staged index.
  if (typeof value !== "string" || (!value.startsWith("./") && !value.startsWith("../")))
    return true;
  relativeImports.push(value);
  return false;
}

function pushAstChildren(node, visitorKeys, stack) {
  for (const key of visitorKeys[node.type] ?? []) {
    const child = node[key];
    if (Array.isArray(child)) {
      for (const item of child) if (item) stack.push(item);
    } else if (child) {
      stack.push(child);
    }
  }
}

function isRelevantCheckoutPath(relPath) {
  if (CHECKOUT_EXTENSION.test(relPath)) return true;
  const slash = relPath.lastIndexOf("/");
  const base = slash === -1 ? relPath : relPath.slice(slash + 1);
  return CHECKOUT_BASENAME.test(base);
}

function inSelectedProject(relPath, selectedProjectScopes, excludedGlobal) {
  if (excludedGlobal.some((prefix) => pathWithin(relPath, prefix))) return false;
  return selectedProjectScopes.some(
    (scope) =>
      pathWithin(relPath, scope.root) &&
      !scope.excluded.some((prefix) => pathWithin(relPath, prefix)),
  );
}

function normalizeRelPath(from, to) {
  const rel = relative(from, to);
  if (isAbsolute(rel) || rel === ".." || rel.startsWith(`..${sep}`)) return null;
  return rel.replaceAll("\\", "/");
}

function pathWithin(relPath, prefix) {
  return prefix === "" || relPath === prefix || relPath.startsWith(`${prefix}/`);
}

function finalizeSnapshot(request, original, snapshot, gitDirectory, indexEntries) {
  const mapped = (path) => {
    const child = relative(original, path);
    if (isAbsolute(child) || child === ".." || child.startsWith(`..${sep}`)) return path;
    return resolve(snapshot, child);
  };
  for (const project of request.projects) {
    const mappedRoot = mapped(project.root);
    if (!existsSync(mappedRoot)) mkdirSync(mappedRoot, { recursive: true });
  }
  // Runtime dependencies remain installed in the original checkout. Git never
  // copies ignored node_modules directories into the source snapshot.
  for (const root of new Set([
    original,
    ...(request.installRoot ? [request.installRoot] : []),
    ...request.projects.map((project) => project.root),
  ])) {
    const modules = join(root, "node_modules");
    const target = mapped(modules);
    if (existsSync(modules) && !existsSync(target)) {
      mkdirSync(dirname(target), { recursive: true });
      symlinkSync(modules, target, "junction");
    }
  }
  request.repositoryRoot = snapshot;
  request.config = mapped(request.config);
  request.excludedDirectories = (request.excludedDirectories ?? []).map(mapped);
  request.paths = request.paths.map(mapped);
  request.metadataPaths = (request.metadataPaths ?? []).map(mapped);
  request.projects = request.projects.map((project) => ({
    ...project,
    root: mapped(project.root),
    excluded: project.excluded.map(mapped),
  }));
  process.env.GIT_DIR = gitDirectory;
  process.env.GIT_WORK_TREE = snapshot;
  return {
    originalPath: (path) => resolve(original, relative(snapshot, path)),
    indexEntries,
    snapshotRoot: snapshot,
  };
}
