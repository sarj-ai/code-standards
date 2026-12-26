// Native Oxlint diagnostics plus official security scan callbacks; no React Doctor CLI.
import { execFile, execFileSync } from "node:child_process";
// eslint-disable-next-line @sarj/prefer-node-fs-promises -- This short-lived adapter performs a bounded synchronous scan and then exits.
import { existsSync, lstatSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { pathToFileURL } from "node:url";
import { promisify } from "node:util";
import {
  hideWarning,
  ignoredFinding,
  ruleSeverity,
  scanSecurity,
  severityOverride,
  sourcePosition,
} from "./react-doctor-scan.mjs";
import { projectSettings } from "./project-settings.mjs";
import { stagedRequest } from "./staged-request.mjs";
import { htmlScriptSource } from "./html-script-source.mjs";
import toolchain from "./typescript.peers.json" with { type: "json" };

function requirePeerVersion(name, actual) {
  const expected = toolchain.peers[name];
  if (actual !== expected) throw new Error(`Expected ${name} ${expected}, found ${actual}`);
}

const request = JSON.parse(process.argv[2] ?? readFileSync(0, "utf8"));
const require = createRequire(join(request.installRoot, "package.json"));
const pluginPath = require.resolve("oxlint-plugin-react-doctor");
const installedPlugin = JSON.parse(
  readFileSync(join(dirname(pluginPath), "../package.json"), "utf8"),
);
requirePeerVersion("oxlint-plugin-react-doctor", installedPlugin.version);
const oxlintRoot = dirname(require.resolve("oxlint/package.json"));
const installedOxlint = JSON.parse(readFileSync(join(oxlintRoot, "package.json"), "utf8"));
requirePeerVersion("oxlint", installedOxlint.version);
const { parseSync, visitorKeys } = createRequire(pluginPath)("oxc-parser");
let plugin;
let core;
let parseHtml = null;
const sources = new Map();
const originalSources = new Map();
const diagnostics = [];
const isExcluded = (absolute) =>
  (request.excludedDirectories ?? []).some((directory) => contains(directory, absolute));
const temporary = mkdtempSync(join(tmpdir(), "standards-doctor-"));

function contains(directory, path) {
  const child = relative(directory, path);
  return child === "" || (!isAbsolute(child) && child !== ".." && !child.startsWith(`..${sep}`));
}

function selectedProject(project) {
  if (request.fullScan) return true;
  return (
    request.paths.some((path) => {
      if (contains(path, project.root)) return true;
      if (project.excluded.some((directory) => contains(directory, path))) return false;
      return contains(project.root, path);
    }) || (request.metadataPaths ?? []).some((path) => contains(dirname(path), project.root))
  );
}

function fullProjectScope(project) {
  return (
    request.fullScan ||
    (request.metadataPaths ?? []).some((path) => contains(dirname(path), project.root))
  );
}

const SKIP_PARTS = new Set([
  "node_modules",
  ".git",
  "dist",
  "build",
  "out",
  ".next",
  "coverage",
  "vendor",
  "__generated__",
]);

function selectedSources(project, stagedContext) {
  let files;
  if (stagedContext) {
    const projectPrefix = relative(stagedContext.snapshotRoot, project.root).replaceAll("\\", "/");
    const prefixWithSlash = projectPrefix ? `${projectPrefix}/` : "";
    files = [];
    for (const entry of stagedContext.indexEntries) {
      if (
        entry.stage !== "0" ||
        (entry.mode !== "100644" && entry.mode !== "100755") ||
        (prefixWithSlash && !entry.path.startsWith(prefixWithSlash))
      )
        continue;
      files.push(prefixWithSlash ? entry.path.slice(prefixWithSlash.length) : entry.path);
    }
  } else {
    files = execFileSync(
      "git",
      ["ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "."],
      { cwd: project.root, encoding: "utf8", maxBuffer: 16 * 1024 * 1024 },
    )
      .split("\0")
      .filter(Boolean);
  }
  return [...new Set(files)]
    .filter((file) => /\.(?:[cm]?[jt]sx?|astro|html)$/i.test(file) && !/\.d\.[cm]?ts$/.test(file))
    .filter((file) => {
      const absolute = resolve(project.root, file);
      if (
        (!stagedContext && (!existsSync(absolute) || !lstatSync(absolute).isFile())) ||
        /\.(?:iife|umd|global|min)\.m?js$/i.test(file) ||
        file.split(/[\\/]/).some((part) => SKIP_PARTS.has(part)) ||
        isExcluded(absolute) ||
        project.excluded.some((path) => contains(path, absolute))
      )
        return false;
      return project.fullScan || request.paths.some((path) => contains(path, absolute));
    })
    .sort();
}

function effectiveNativeSeverity(entry, config) {
  const severity = ruleSeverity(entry, config);
  if (severity === "warn" && hideWarning(severity, severityOverride(entry, config), config))
    return "off";
  return severity;
}

async function nativeDiagnostics(project, config, settings) {
  if (!project.files.length) return [];
  const capabilities = new Set(settings.capabilities);
  const rules = Object.fromEntries(
    plugin.REACT_DOCTOR_RULES.filter((entry) => {
      const rule = entry.rule;
      return (
        !rule.scan &&
        rule.execution !== "project" &&
        (rule.requires ?? []).every((cap) => capabilities.has(cap)) &&
        !(rule.disabledWhen ?? []).some((cap) => capabilities.has(cap)) &&
        (rule.framework === "global" || rule.requires || rule.framework === settings.framework)
      );
    }).map((entry) => [entry.key, effectiveNativeSeverity(entry, config)]),
  );
  const configPath = join(temporary, "oxlint.config.json");
  // Oxlint validates plugin paths with the native filesystem before importing them.
  // A physical entrypoint lets Yarn's ESM loader resolve the official plugin in ZipFS.
  const nativePluginPath = join(temporary, "react-doctor-plugin.mjs");
  writeFileSync(
    nativePluginPath,
    `export { default } from ${JSON.stringify(pathToFileURL(pluginPath).href)};\n`,
  );
  writeFileSync(
    configPath,
    JSON.stringify({
      plugins: request.includeCompiler ? ["react"] : [],
      categories: { correctness: "off" },
      jsPlugins: [{ name: "react-doctor", specifier: nativePluginPath }],
      settings: {
        "react-doctor": {
          ...settings,
          serverAuthFunctionNames: config.serverAuthFunctionNames ?? [],
        },
      },
      rules: { ...rules, ...nativeCompilerRules(config, project, settings) },
    }),
  );
  if (parseHtml === null && project.files.some((file) => /\.html$/i.test(file))) {
    parseHtml = (await import(pathToFileURL(require.resolve("parse5")))).parse;
  }
  const findings = [];
  for (const files of sourceBatches(project))
    findings.push(...(await runNativeBatch(files, project.root, configPath, config)));
  return findings;
}

function nativeCompilerRules(config, project, settings) {
  if (!request.includeCompiler || !settings.compilerChecks) return {};
  // The full gate already runs these native rules. component-hook-factories
  // was removed upstream in 7.1.0 and its implementation returns no visitors.
  const pkg = JSON.parse(readFileSync(join(project.root, "package.json"), "utf8"));
  const isLibrary = pkg.name && pkg.exports != null && pkg.private !== true;
  const rules = Object.entries(core.REACT_COMPILER_RULES).filter(
    ([key]) => !["react-hooks-js/todo", "react-hooks-js/component-hook-factories"].includes(key),
  );
  return Object.fromEntries(
    rules.map(([key, severity]) => {
      const targetKey =
        key === "react-hooks-js/hooks"
          ? "react/rules-of-hooks"
          : key.replace("react-hooks-js/", "react/");
      if (
        isLibrary &&
        key === "react-hooks-js/static-components" &&
        config.rules?.[key] === undefined
      ) {
        return [targetKey, "off"];
      }
      const entry = {
        key,
        id: key.slice("react-hooks-js/".length),
        rule: { severity, category: "React Compiler" },
      };
      return [targetKey, effectiveNativeSeverity(entry, config)];
    }),
  );
}

function* sourceBatches(project) {
  let files = [];
  let size = 0;
  // Leave room for the executable and config on Windows' 32 KiB command line.
  for (const file of project.files) {
    let absolute = resolve(project.root, file);
    if (/\.html$/i.test(file)) {
      const prepared = join(temporary, `${originalSources.size}.astro`);
      writeFileSync(prepared, htmlScriptSource(readFileSync(absolute, "utf8"), parseHtml));
      originalSources.set(prepared, absolute);
      absolute = prepared;
    }
    const length = Buffer.byteLength(absolute) + 3;
    if (files.length && size + length > 16000) {
      yield files;
      files = [];
      size = 0;
    }
    files.push(absolute);
    size += length;
  }
  if (files.length) yield files;
}

async function runNativeBatch(files, root, configPath, config) {
  const result = await promisify(execFile)(
    process.execPath,
    [join(oxlintRoot, "bin/oxlint"), "-c", configPath, "--format=json", "--", ...files],
    { cwd: temporary, encoding: "utf8", timeout: 600000, maxBuffer: 16 * 1024 * 1024 },
  ).catch((error) => {
    if (error.code === 1) return error;
    const output = Number.isInteger(error.code) ? error.stderr || error.stdout : "";
    throw new Error(`Oxlint failed: ${output || error.message}`);
  });
  let report;
  try {
    report = JSON.parse(result.stdout);
  } catch {
    throw new Error(`Oxlint failed: ${result.stderr || result.stdout}`);
  }
  if (report["number_of_files"] !== files.length)
    throw new Error(
      `Oxlint analyzed ${report["number_of_files"]} of ${files.length} selected files`,
    );
  for (const record of report.diagnostics) {
    if (!record.code || record.message.startsWith("Error running JS plugin"))
      throw new Error(`Oxlint failed: ${record.message}`);
  }
  return report.diagnostics.flatMap((record) => nativeFinding(record, root, config));
}

function nativeFinding(record, root, config) {
  // Native reports may use paths relative to the invocation working directory.
  const filename = resolve(temporary, record.filename);
  record.filename = originalSources.get(filename) ?? filename;
  const rule = record.code.slice(record.code.indexOf("(") + 1, -1);
  const severity = record.severity === "warning" ? "warn" : "error";
  const finding = oxlintFinding(record, root, rule, severity);
  const key = legacyRuleKey(finding);
  const override = severityOverride(
    { key, id: rule, rule: { category: "React Compiler" } },
    config,
  );
  if (hideWarning(severity, override, config)) return [];
  const file = sourceFile(resolve(root, record.filename), root);
  if (ignoredFinding(file, finding, key, config)) return [];
  const offset = record.labels?.[0]?.span?.offset;
  if (offset !== undefined) finding.sourcePosition = sourcePosition(file.content, offset);
  return [finding];
}

function sourceFile(filename, root) {
  if (sources.has(filename)) return sources.get(filename);
  const content = readFileSync(filename, "utf8");
  const openers = [];
  if (content.includes("react-doctor-disable-next-line") && /\.[cm]?[jt]sx$/.test(filename)) {
    const visit = (node) => {
      if (node.type === "JSXOpeningElement")
        openers.push({
          start: content.slice(0, node.start).split("\n").length,
          end: content.slice(0, node.end).split("\n").length,
        });
      for (const key of visitorKeys[node.type] ?? []) {
        const children = Array.isArray(node[key]) ? node[key] : [node[key]];
        for (const child of children) if (child) visit(child);
      }
    };
    visit(parseSync(filename, content).program);
  }
  const file = { relativePath: relative(root, filename).replaceAll("\\", "/"), content, openers };
  sources.set(filename, file);
  return file;
}

function oxlintFinding(record, root, rule, severity) {
  const namespace = record.code.slice(0, record.code.indexOf("("));
  const pluginName = namespace === "react-hooks" ? "react" : namespace;
  const span = record.labels?.[0]?.span;
  return {
    filePath: relative(root, record.filename).replaceAll("\\", "/"),
    plugin: pluginName,
    rule,
    severity: severity === "warn" ? "warning" : "error",
    message: record.message,
    line: span?.line ?? 1,
    column: span?.column ?? 1,
    help: record.help,
  };
}

function legacyRuleKey(finding) {
  if (finding.plugin !== "react") return `react-doctor/${finding.rule}`;
  return `react-hooks-js/${finding.rule === "rules-of-hooks" ? "hooks" : finding.rule}`;
}

try {
  const initialProjects = request.projects.filter(selectedProject);
  if (initialProjects.length > 0) {
    // Overlap async Git snapshot checkout with loading the large plugin and core bundles.
    const [stagedContext, loadedPlugin, loadedCore] = await Promise.all([
      request.staged
        ? stagedRequest(request, temporary, {
            selectedProjects: initialProjects,
            parser: { parseSync, visitorKeys },
          })
        : Promise.resolve(null),
      import(pathToFileURL(pluginPath)),
      import(pathToFileURL(require.resolve("oxlint-plugin-react-doctor/core"))),
    ]);
    plugin = loadedPlugin;
    core = loadedCore;
    const originalPath = stagedContext ? stagedContext.originalPath : (path) => path;
    for (const project of request.projects.filter(selectedProject)) {
      project.fullScan = fullProjectScope(project);
      let config;
      if (request.config.endsWith(".json")) {
        config = JSON.parse(readFileSync(request.config, "utf8"));
      } else {
        if (request.trustRepositoryCode !== true)
          throw new Error("Executable Doctor config requires --trust-repository-code");
        config = (await import(pathToFileURL(request.config).href)).default;
      }
      // eslint-disable-next-line @sarj/no-runtime-typeof -- Module exports and parsed JSON are raw boundary values; reject non-object configs before native callbacks.
      if (config === null || typeof config !== "object" || Array.isArray(config))
        throw new Error("Doctor config must export an object");
      project.files = selectedSources(project, stagedContext);
      const settings = projectSettings(project.root, core, request.repositoryRoot, parseSync);
      // Oxlint runs in its own process while this one scans the project files.
      const [native, security] = await Promise.allSettled([
        nativeDiagnostics(project, config, settings),
        (async () =>
          scanSecurity(
            project.root,
            core,
            config,
            project.excluded,
            isExcluded,
            { parseSync, visitorKeys },
            { staged: Boolean(stagedContext) },
          ))(),
      ]);
      if (native.status === "rejected") throw native.reason;
      if (security.status === "rejected") throw security.reason;
      const findings = [...native.value, ...security.value];
      diagnostics.push(
        ...findings.map((finding) => ({
          ...finding,
          filePath: originalPath(resolve(project.root, finding.filePath)),
          plugin: finding.plugin ?? "react-doctor",
        })),
      );
    }
  }
  console.log(JSON.stringify({ complete: true, diagnostics }));
} finally {
  rmSync(temporary, { recursive: true, force: true });
}
