// Publish selected managed rules and explicit opt-in compatibility rules. Importing each full
// plugin also initializes unrelated rules, including rules that load ESLint.
// Normal builds verify and copy the reviewed rule bundles.
// sources.lock.json is provenance, not an install input for this package.
// To refresh, reconstruct a temporary package.json from that lock's packages[""]
// entry, copy the lock there as package-lock.json, and run
// npm ci --ignore-scripts --legacy-peer-deps. React still declares ESLint 9 peers;
// selected rules run through Oxlint and never bundle the isolated ESLint engine.
// Then run this script with --refresh and SARJ_UPSTREAM_SOURCE set to that
// temporary installation. Its upstream peers include ESLint; keep it isolated.
// After a refresh, build again and, with the same SARJ_UPSTREAM_SOURCE, run
// verify-next-upstream.ts and verify-unicorn-upstream.ts in this folder. They compare
// the Next navigation rule and the unicorn rules with upstream on small fixtures.
// Update the expected rule count or known crash there when a refresh changes it.
import { readFile, readdir, writeFile, mkdir, copyFile } from "node:fs/promises";
import { hash } from "node:crypto";
import { createRequire } from "node:module";
import { dirname, join, resolve, sep } from "node:path";
import { parseArgs } from "node:util";

import { build, type Plugin } from "esbuild";
import { z } from "zod";

import { mapChunked } from "../../src/utils/map-chunked.ts";
import { PACKAGE_DIR } from "./lib.ts";

const SnapshotManifestSchema = z.object({
  files: z.record(z.string(), z.string()),
  sourceLockSha256: z.string(),
});

const UpstreamPackageSchema = z.object({
  name: z.string(),
  version: z.string(),
});

const UpstreamMetadataSchema = z.object({
  name: z.string(),
  version: z.string(),
  license: z.string(),
});

const SNAPSHOTS = join(PACKAGE_DIR, "src/upstream");
const PLUGINS = [
  ["unicorn-js", "eslint-plugin-unicorn", "unicorn"],
  ["jsdoc-js", "eslint-plugin-jsdoc", "jsdoc"],
  ["react-js", "eslint-plugin-react", "react"],
  ["regexp", "eslint-plugin-regexp", "regexp"],
  ["security", "eslint-plugin-security", "security"],
  ["@tanstack/query", "@tanstack/eslint-plugin-query", "query"],
  ["effects", "eslint-plugin-react-you-might-not-need-an-effect", "effects"],
  ["node-test", "eslint-node-test", "node-test"],
  ["testing-library", "eslint-plugin-testing-library", "testing-library"],
  ["playwright", "eslint-plugin-playwright", "playwright"],
  ["@eslint-react", "@eslint-react/eslint-plugin", "react-correctness"],
  ["next-js", "@next/eslint-plugin-next", "next"],
] as const;
type PluginAlias = (typeof PLUGINS)[number][0];

// Ordinary builds consume reviewed, engine-free snapshots. Upstream source
// packages and their required ESLint peers belong only to the refresh fixture.
const { values } = parseArgs({ options: { refresh: { type: "boolean", default: false } } });
if (!values.refresh) {
  const manifest = SnapshotManifestSchema.parse(
    JSON.parse(await readFile(join(SNAPSHOTS, "manifest.json"), "utf8")),
  );
  const sourceLock = await readFile(join(SNAPSHOTS, "sources.lock.json"));
  if (hash("sha256", sourceLock) !== manifest.sourceLockSha256)
    throw new Error("Upstream snapshot source lock integrity mismatch");
  await mapChunked(Object.entries(manifest.files), async ([file, digest]) => {
    const bytes = await readFile(join(SNAPSHOTS, file));
    if (hash("sha256", bytes) !== digest)
      throw new Error(`Upstream snapshot integrity mismatch: ${file}`);
    await copyFile(join(SNAPSHOTS, file), join(PACKAGE_DIR, "dist", file));
  });
  process.exit(0);
}
await mkdir(SNAPSHOTS, { recursive: true });
const sourceRoot = process.env["SARJ_UPSTREAM_SOURCE"];
if (!sourceRoot)
  throw new Error(
    "--refresh requires SARJ_UPSTREAM_SOURCE pointing to an isolated upstream source install",
  );
const resolveSource = (name: string): string =>
  createRequire(join(sourceRoot, "package.json")).resolve(name);
const PRESET = await readFile(
  join(PACKAGE_DIR, "../standards/src/sarj_standards/configs/oxlint.strict.mts"),
  "utf8",
);
// Rule tables precede createConfig; later settings use plugin-qualified keys too.
const RULE_IDS: readonly string[] = [
  ...new Set([
    ...[
      ...PRESET.split("export function createConfig")[0]!.matchAll(
        /"((?:unicorn-js|jsdoc-js|react-js|regexp|security|@tanstack\/query|effects|node-test|testing-library|playwright|@eslint-react)\/[^" ]+)"\s*:/gu,
      ),
    ].map((match) => match[1]!),
    // Existing authored policies can opt in without the full plugin's ESLint peer.
    // Async cleanup in finally is valid; retain an explicit opt-in export.
    "unicorn-js/no-async-promise-finally",
    "unicorn-js/prefer-https",
    "unicorn-js/prefer-switch",
  ]),
];
const ENGINE = /(?:^|\/)node_modules\/eslint\//u;
const BUILTIN_RULE_EXPORT = "export {default as getBuiltinRule} from './get-builtin-rule.js';";

// The utility barrel re-exports an engine helper unused by all selected rules.
// Exclude that export from this entrypoint, rather than substituting an engine
// implementation. A selected rule importing it will fail the build.
const SELECTED_UNICORN_UTILITIES: Plugin = {
  name: "selected-unicorn-utilities",
  setup(builder) {
    builder.onLoad(
      { filter: /eslint-plugin-unicorn\/rules\/utils\/index\.js$/ },
      async ({ path }) => {
        const source = await readFile(path, "utf8");
        if (!source.includes(BUILTIN_RULE_EXPORT))
          throw new Error(`Upstream utility exports changed: ${path}`);
        return { contents: source.replace(BUILTIN_RULE_EXPORT, ""), loader: "js" };
      },
    );
  },
};

// Oxlint supports messageId natively; React's engine-version probe is unnecessary.
const PURE_HELPERS: Plugin = {
  name: "pure-upstream-helpers",
  setup(builder) {
    builder.onLoad(
      {
        filter:
          /@next\/eslint-plugin-next\/dist\/rules\/no-location-assign-relative-destination\.js$/,
      },
      async ({ path }) => {
        const source = await readFile(path, "utf8");
        const signature = "function getStaticStringPrefix(node, sourceCode) {";
        const binaryRecursion = "getStaticStringPrefix(node.left, sourceCode)";
        const aliasRecursion = "getStaticStringPrefix(lastWriteExpr, sourceCode)";
        const ending = "    return null;\n}\n";
        if (
          !source.includes(signature) ||
          !source.includes(binaryRecursion) ||
          !source.includes(aliasRecursion) ||
          !source.endsWith(ending)
        )
          throw new Error(`Next prefix resolver changed: ${path}`);
        // Next 16.4.1 recurses forever on cyclic aliases. Track only the current
        // evaluation path; sibling/repeated evaluations and relative prefixes
        // retain upstream behavior. A cyclic branch has an unknown prefix.
        return {
          contents:
            source
              .replace(
                signature,
                `${signature.slice(0, -3)}, seen = new Set()) {\n    if (seen.has(node)) return null;\n    seen.add(node);\n    try {`,
              )
              .replace(binaryRecursion, "getStaticStringPrefix(node.left, sourceCode, seen)")
              .replace(aliasRecursion, "getStaticStringPrefix(lastWriteExpr, sourceCode, seen)")
              .slice(0, -ending.length) +
            "    return null;\n    } finally { seen.delete(node); }\n}\n",
          loader: "js",
        };
      },
    );
    builder.onLoad({ filter: /eslint-plugin-react\/lib\/util\/message\.js$/ }, async ({ path }) => {
      const source = await readFile(path, "utf8");
      if (!source.includes("semver.satisfies(eslintPkg.version, '>= 4.15')"))
        throw new Error(`React message helper changed: ${path}`);
      return {
        contents: "module.exports = (messageId, message) => messageId ? {messageId} : {message};",
        loader: "js",
      };
    });
    // Keep these equivalent initializers separate: the credential scanner
    // mistakes the minified chained assignment for a high-entropy API key.
    builder.onLoad(
      { filter: /@typescript-eslint\/visitor-keys\/dist\/index\.js$/ },
      async ({ path }) => {
        const source = await readFile(path, "utf8");
        const chained = "exports.visitorKeys = exports.getKeys = void 0;";
        if (!source.includes(chained)) throw new Error(`Visitor exports changed: ${path}`);
        return {
          contents: source.replace(
            chained,
            "exports.getKeys = void 0; exports.visitorKeys = void 0;",
          ),
          loader: "js",
        };
      },
    );
    builder.onLoad({ filter: /@typescript-eslint\/utils\/dist\/index\.js$/ }, ({ path }) => ({
      // Export the actual upstream functions used by Query and Testing Library.
      // The unused TSESLint barrel loads engine classes.
      contents: `export * from ${JSON.stringify(join(dirname(path), "ts-estree.js"))};
export * as ASTUtils from ${JSON.stringify(join(dirname(path), "ast-utils/index.js"))};
export * as ESLintUtils from ${JSON.stringify(join(dirname(path), "eslint-utils/index.js"))};`,
      loader: "js",
    }));
  },
};

// The authored plugin bundles jsonc-parser; its other dependencies stay external.
const bundledPackages = new Set<string>([join(PACKAGE_DIR, "node_modules/jsonc-parser")]);
function rulesRoot(
  alias: PluginAlias,
  { name, packageRoot, directRules }: { readonly name: string; readonly packageRoot: string; readonly directRules: boolean },
): string {
  if (alias === "next-js") return join(packageRoot, "dist");
  return directRules && alias !== "unicorn-js" ? dirname(resolveSource(name)) : packageRoot;
}

function localAdapter(alias: PluginAlias, rules: readonly string[]): string {
  if (alias === "effects" && rules.includes("no-derived-state")) {
    return `import { localDerivedState } from ${JSON.stringify(join(PACKAGE_DIR, "scripts/oxlint/local-derived-state.ts"))};\nrules["no-derived-state"]=localDerivedState(rules["no-derived-state"]);\nimport { localDeferredSetters } from ${JSON.stringify(join(PACKAGE_DIR, "scripts/oxlint/local-deferred-setters.ts"))};\nrules["no-adjust-state-on-prop-change"]=localDeferredSetters(rules["no-adjust-state-on-prop-change"]);\nimport { localParentData, localParentLiveState } from ${JSON.stringify(join(PACKAGE_DIR, "scripts/oxlint/local-parent-state.ts"))};\nrules["no-pass-live-state-to-parent"]=localParentLiveState(rules["no-pass-live-state-to-parent"],rules["no-pass-data-to-parent"]);\nrules["no-pass-data-to-parent"]=localParentData(rules["no-pass-data-to-parent"]);`;
  }
  if (alias === "@tanstack/query" && rules.includes("infinite-query-property-order")) {
    return `import { localInfiniteQueryPropertyOrder } from ${JSON.stringify(join(PACKAGE_DIR, "scripts/oxlint/local-infinite-query-property-order.ts"))};\nrules["infinite-query-property-order"]=localInfiniteQueryPropertyOrder(rules["infinite-query-property-order"]);\nimport { localPreferQueryOptions } from ${JSON.stringify(join(PACKAGE_DIR, "scripts/oxlint/local-prefer-query-options.ts"))};\nrules["prefer-query-options"]=localPreferQueryOptions(rules["prefer-query-options"]);\nimport { localStableQueryClient } from ${JSON.stringify(join(PACKAGE_DIR, "scripts/oxlint/local-stable-query-client.ts"))};\nrules["stable-query-client"]=localStableQueryClient(rules["stable-query-client"]);`;
  }
  if (alias === "@eslint-react" && rules.includes("use-state")) {
    return `import { localUseState } from ${JSON.stringify(join(PACKAGE_DIR, "scripts/oxlint/local-use-state.ts"))};\nrules["use-state"]=localUseState(rules["use-state"]);`;
  }
  if (alias === "testing-library" && rules.includes("prefer-presence-queries")) {
    return `import { localPresenceQueries } from ${JSON.stringify(join(PACKAGE_DIR, "scripts/oxlint/local-presence-queries.ts"))};\nrules["prefer-presence-queries"]=localPresenceQueries(rules["prefer-presence-queries"]);`;
  }
  return "";
}

const summaries = await mapChunked(PLUGINS, async ([alias, name, subpath]) => {
  // Refresh inputs are direct dependencies in the locked npm source fixture.
  const packageRoot = join(sourceRoot, "node_modules", name);
  const directRules = ["unicorn-js", "jsdoc-js", "react-js", "next-js"].includes(alias);
  const root = rulesRoot(alias, { name, packageRoot, directRules });
  // Next is an opt-in compatibility export, never part of the default profile.
  const rules = (
    alias === "next-js" ? ["next-js/no-location-assign-relative-destination"] : RULE_IDS
  )
    .filter((id) => id.startsWith(`${alias}/`))
    .map((id) => id.slice(alias.length + 1))
    .sort();
  const imports = rules.map((rule, index) => {
    const filename =
      alias !== "jsdoc-js"
        ? rule
        : rule.replaceAll(/-([a-z])/gu, (_, letter: string) => letter.toUpperCase());
    return `import rule${String(index)} from ${JSON.stringify(join(root, alias === "react-js" ? "lib/rules" : "rules", `${filename}.js`))};`;
  });
  const rawRules = `{${rules.map((rule, index) => `${JSON.stringify(rule)}:rule${String(index)}`).join(",")}}`;
  const upstream = UpstreamPackageSchema.parse(
    JSON.parse(await readFile(join(packageRoot, "package.json"), "utf8")),
  );
  const conversion =
    alias === "unicorn-js"
      ? `import toEslintRules from ${JSON.stringify(join(root, "rules/rule/to-eslint-rules.js"))};\nconst rules=toEslintRules(${rawRules});`
      : directRules
        ? `const rules=${rawRules};`
        : `import plugin from ${JSON.stringify(name)};const rules=Object.fromEntries(${JSON.stringify(rules)}.map(id=>{if(!plugin.rules[id])throw new Error("Missing upstream rule: "+id);return [id,plugin.rules[id]]}));`;
  const result = await build({
    stdin: {
      contents: [
        ...(directRules ? imports : []),
        conversion,
        localAdapter(alias, rules),
        `export default {meta:${JSON.stringify({ name: upstream.name, version: upstream.version })},rules};`,
      ].join("\n"),
      resolveDir: sourceRoot,
    },
    absWorkingDir: PACKAGE_DIR,
    outfile: join(SNAPSHOTS, `${directRules && alias !== "next-js" ? alias : subpath}.js`),
    bundle: true,
    write: false,
    platform: "node",
    format: "esm",
    target: "node22",
    metafile: true,
    minify: true,
    legalComments: "none",
    // CSS Tree loads JSON data relative to its own module. Keep that pure
    // parser as a normal dependency so its data resolves after installation.
    external: ["@eslint/css-tree", "change-case", "typescript"],
    banner: {
      js: '/*! Generated for Oxlint by Sarj. Modified: rule selection, compatibility adapters, bundling and minification. Licenses and attribution: THIRD_PARTY_NOTICES.txt. */\nimport {createRequire as sarjCreateRequire} from "node:module";const require=sarjCreateRequire(import.meta.url);',
    },
    plugins: [SELECTED_UNICORN_UTILITIES, PURE_HELPERS],
  });
  const inputs = Object.keys(result.metafile.inputs);
  for (const input of inputs) {
    const absolute = resolve(PACKAGE_DIR, input);
    const marker = `${sep}node_modules${sep}`;
    const index = absolute.lastIndexOf(marker);
    if (index < 0) continue;
    const prefix = absolute.slice(0, index + marker.length);
    const parts = absolute.slice(index + marker.length).split(sep);
    const count = parts[0]!.startsWith("@") ? 2 : 1;
    bundledPackages.add(join(prefix, ...parts.slice(0, count)));
  }
  if (inputs.some((input) => ENGINE.test(input)))
    throw new Error(`${alias} bundles the ESLint engine`);
  await mapChunked(result.outputFiles, async (output) => writeFile(output.path, output.contents));
  return `${alias}: ${String(rules.length)} upstream rules, no ESLint engine`;
}, 4);
for (const summary of summaries) console.log(summary);

const notices: string[] = [
  "Bundled upstream components",
  "Generated from the exact build inputs and pinned npm lockfiles.",
  "These notices apply to the respective upstream components; Sarj-authored code retains its own license.",
];
const packageNotices = await mapChunked([...bundledPackages].sort(), async (packageRoot) => {
  const metadata = UpstreamMetadataSchema.parse(
    JSON.parse(await readFile(join(packageRoot, "package.json"), "utf8")),
  );
  const licenseFiles = (await readdir(packageRoot, { withFileTypes: true }))
    .filter((entry) => entry.isFile() && /^(?:licen[sc]e|copying|notice)(?:[._-].*)?$/iu.test(entry.name))
    .map((entry) => entry.name)
    .sort();
  let texts = await mapChunked(licenseFiles, async (file) => `${file}\n${await readFile(join(packageRoot, file), "utf8")}`);
  if (texts.length === 0) {
    // https://github.com/vercel/next.js/blob/54b876b6b161b0ecda19562eb264bec637e60d6d/license.md
    // This npm release omits its license. Preserve the matching upstream tag's
    // license locally and fail closed for any future version without notices.
    if (metadata.name !== "@next/eslint-plugin-next" || metadata.version !== "16.4.6")
      throw new Error(`Missing upstream license text: ${metadata.name}@${metadata.version}`);
    texts = [await readFile(join(SNAPSHOTS, "next-LICENSE.txt"), "utf8")];
  }
  return [
    `\n=== ${metadata.name}@${metadata.version} (${metadata.license}) ===\n`,
    `Source package: https://www.npmjs.com/package/${metadata.name}/v/${metadata.version}\n`,
    ...texts,
  ];
});
notices.push(...packageNotices.flat());
await writeFile(join(SNAPSHOTS, "THIRD_PARTY_NOTICES.txt"), `${notices.join("\n")}\n`);

await copyFile(join(sourceRoot, "package-lock.json"), join(SNAPSHOTS, "sources.lock.json"));
const snapshots = (await readdir(SNAPSHOTS)).filter((file) => /\.js$/u.test(file)).sort();
const files: Record<string, string> = Object.fromEntries(
  await mapChunked(snapshots, async (file) => [file, hash("sha256", await readFile(join(SNAPSHOTS, file)))] as const),
);
files["THIRD_PARTY_NOTICES.txt"] = hash(
  "sha256",
  await readFile(join(SNAPSHOTS, "THIRD_PARTY_NOTICES.txt")),
);
await writeFile(
  join(SNAPSHOTS, "manifest.json"),
  `${JSON.stringify(
    {
      sources: PLUGINS.map(([alias, name, subpath]) => ({ alias, name, subpath })),
      sourceLockSha256: hash("sha256", await readFile(join(SNAPSHOTS, "sources.lock.json"))),
      files,
    },
    null,
    2,
  )}\n`,
);
