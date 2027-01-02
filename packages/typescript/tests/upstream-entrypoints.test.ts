import { spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { afterAll, beforeAll, expect, it } from "vitest";

import { ALL_TEST_FRAMEWORKS, createConfig, jsPlugins } from "./managed-config/managed-config.js";

const PACKAGE = fileURLToPath(new URL("../", import.meta.url));
const PEERS = JSON.parse(
  await readFile(
    new URL("../../standards/src/sarj_standards/configs/typescript.peers.json", import.meta.url),
    "utf8",
  ),
) as { peers: Record<string, string> };
const MANAGED = createConfig({ testFrameworks: ALL_TEST_FRAMEWORKS });
const ROOT = await mkdtemp(join(tmpdir(), "standalone-upstream-"));
const GUARD = `import {registerHooks} from "node:module";
registerHooks({resolve(specifier, context, next) {
  if (specifier === "eslint" || specifier.startsWith("eslint/")) throw new Error("ESLint runtime import: " + specifier);
  return next(specifier, context);
}});`;

function command(executable: string, args: readonly string[], cwd = ROOT): string {
  const result = spawnSync(executable, args, { cwd, encoding: "utf8", timeout: 60_000 });
  if (result.error) throw result.error;
  expect(result.status, `${result.stdout}\n${result.stderr}`).toBe(0);
  return result.stdout;
}

beforeAll(async () => {
  const packed = JSON.parse(
    command("npm", ["pack", "--ignore-scripts", "--json", "--pack-destination", ROOT], PACKAGE),
  ) as Record<string, { filename: string }>;
  await writeFile(
    join(ROOT, "package.json"),
    '{"name":"standalone-upstream-test","private":true,"type":"module"}\n',
  );
  command("npm", [
    "install",
    "--ignore-scripts",
    "--no-audit",
    "--no-fund",
    ...Object.entries(PEERS.peers).map(([name, version]) =>
      name === "@sarj/eslint-plugin"
        ? join(ROOT, Object.values(packed)[0]!.filename)
        : `${name}@${version}`,
    ),
  ]);
  await writeFile(join(ROOT, "guard.mjs"), GUARD);
}, 60_000);

afterAll(async () => {
  await rm(ROOT, { recursive: true, force: true });
});

it("freshly installs and loads the selected upstream rules with no ESLint package or imports", async () => {
  const lock = JSON.parse(await readFile(join(ROOT, "package-lock.json"), "utf8")) as {
    packages: Record<string, unknown>;
  };
  expect(
    Object.keys(lock.packages).filter((path) => /(?:^|\/)node_modules\/eslint$/u.test(path)),
  ).toEqual([]);
  await writeFile(
    join(ROOT, "probe.mjs"),
    `${GUARD}
const loaded = {};
for (const {name,specifier} of ${JSON.stringify(jsPlugins(MANAGED))}) {
  const plugin = (await import(specifier)).default;
  loaded[name] = Object.keys(plugin.rules).sort();
}
await import("oxlint-plugin-react-doctor");
await import("oxlint-plugin-react-doctor/core");
await import("@sarj/eslint-plugin");
const css = (await import("@sarj/eslint-plugin/stylelint")).default;
const cssNames = (Array.isArray(css) ? css : [css]).map((plugin) => plugin.ruleName);
if (!["@sarj/no-dead-vendor-property", "@sarj/no-fixed-font-size", "@sarj/no-fixed-line-height", "@sarj/no-layout-animation", "@sarj/no-literal-color-outside-token", "@sarj/no-modern-shorthand-reset", "@sarj/no-unlayered-tailwind-base", "@sarj/no-unsafe-outline-none", "@sarj/prefer-axis-shorthand", "@sarj/prefer-media-query-range", "@sarj/require-reduced-motion-guard"].every((name) => cssNames.includes(name))) throw new Error("Missing packaged CSS rule");
const next = (await import("@sarj/eslint-plugin/next")).default;
if (Object.keys(next.rules).join() !== "no-location-assign-relative-destination") throw new Error("Unexpected Next rule export");
console.log(JSON.stringify(loaded));`,
  );
  const loaded = JSON.parse(command(process.execPath, ["probe.mjs"])) as {
    [alias: string]: string[];
  };
  const configured = new Set(
    [MANAGED.rules, ...(MANAGED.overrides ?? []).map((override) => override.rules)].flatMap(
      (rules) => Object.keys(rules ?? {}),
    ),
  );
  const selected = (alias: string): string[] =>
    [...configured]
      .filter((id) => id.startsWith(`${alias}/`))
      .map((id) => id.slice(alias.length + 1))
      .sort();
  const plugins = jsPlugins(MANAGED);
  const ownedPlugins = plugins.filter(({ specifier }) => specifier.startsWith("@sarj/eslint-plugin/"));
  const externalPlugins = plugins.filter(({ specifier }) => !specifier.startsWith("@sarj/eslint-plugin/"));
  expect(Math.min(ownedPlugins.length, externalPlugins.length)).toBeGreaterThan(0);
  for (const { name } of ownedPlugins) {
    expect(loaded[name]).toEqual(
      [
        ...selected(name),
        ...(name === "unicorn-js" ? ["no-async-promise-finally", "prefer-https", "prefer-switch"] : []),
      ].sort(),
    );
  }
  for (const { name } of externalPlugins) {
    expect(loaded[name]).toEqual(expect.arrayContaining(selected(name)));
  }
});

it("matches pinned upstream Oxlint 1.91 findings and fixes after a fresh ESLint-free install", async () => {
  await writeFile(
    join(ROOT, "oxlint.config.mjs"),
    `import "./guard.mjs";
export default {
  categories:{correctness:"off"},
  jsPlugins:[{name:"unicorn-js",specifier:"@sarj/eslint-plugin/unicorn"},{name:"jsdoc-js",specifier:"@sarj/eslint-plugin/jsdoc"}],
  rules:{"unicorn-js/prefer-type-error":"error","jsdoc-js/no-restricted-syntax":["error",{contexts:[{context:"FunctionDeclaration",message:"No implementation JSDoc"}]}]}
};`,
  );
  await writeFile(
    join(ROOT, "invalid.ts"),
    '/** implementation */\nexport function fail(value: unknown) { if (typeof value !== "string") throw new Error("Expected a string"); }\n',
  );
  const lint = spawnSync(
    process.execPath,
    ["node_modules/oxlint/bin/oxlint", "-c", "oxlint.config.mjs", "--format=json", "invalid.ts"],
    { cwd: ROOT, encoding: "utf8", timeout: 30_000 },
  );
  expect(lint.error).toBeUndefined();
  expect(lint.status, lint.stderr).toBe(1);
  const output = JSON.parse(lint.stdout) as { diagnostics: { code: string }[] };
  expect(output.diagnostics).toEqual([
    {
      message: "No implementation JSDoc",
      code: "jsdoc-js(no-restricted-syntax)",
      severity: "error",
      filename: "invalid.ts",
      labels: [{ span: { offset: 0, length: 21, line: 1, column: 1 } }],
    },
    {
      message: "`new Error()` is too unspecific for a type check. Use `new TypeError()` instead.",
      code: "unicorn-js(prefer-type-error)",
      severity: "error",
      filename: "invalid.ts",
      labels: [{ span: { offset: 102, length: 5, line: 2, column: 81 } }],
    },
  ]);
  expect(output.diagnostics.map((diagnostic) => diagnostic.code).sort()).toEqual([
    "jsdoc-js(no-restricted-syntax)",
    "unicorn-js(prefer-type-error)",
  ]);
  const fixed = spawnSync(
    process.execPath,
    ["node_modules/oxlint/bin/oxlint", "-c", "oxlint.config.mjs", "--fix", "invalid.ts"],
    { cwd: ROOT, encoding: "utf8", timeout: 30_000 },
  );
  expect(fixed.error).toBeUndefined();
  expect(fixed.status, `${fixed.stdout}\n${fixed.stderr}`).toBe(1);
  expect(await readFile(join(ROOT, "invalid.ts"), "utf8")).toBe(
    '/** implementation */\nexport function fail(value: unknown) { if (typeof value !== "string") throw new TypeError("Expected a string"); }\n',
  );
});

it("reports local and direct state updates through their respective rules", async () => {
  await writeFile(
    join(ROOT, "effects.config.mjs"),
    `import "./guard.mjs";
export default {plugins:["react"], categories:{correctness:"off"},
jsPlugins:[{name:"effects",specifier:"@sarj/eslint-plugin/effects"}],
rules:${JSON.stringify({
      "react/set-state-in-effect": MANAGED.rules?.["react/set-state-in-effect"],
      "effects/no-derived-state": MANAGED.rules?.["effects/no-derived-state"],
    })}};`,
  );
  const source = `import { useEffect as useQueueEffect, useState as useQueueState } from "react";

export function HelperQueue({ items }) {
  const [rows, setRows] = useQueueState([]);
  useQueueEffect(() => {
    const refresh = () => setRows(items.filter((item) => item.ready));
    refresh(); // The local helper reaches the setter during the effect.
  }, [items]);
  return <output>{rows.length}</output>;
}

export function DirectQueue({ items }) {
  const [rows, setRows] = useQueueState([]);
  useQueueEffect(() => {
    setRows(items.filter((item) => item.ready)); // Native diagnostic.
  }, [items]);
  return <output>{rows.length}</output>;
}

export function EditableQueue({ items }) {
  const [rows, setRows] = useQueueState([]);
  useQueueEffect(() => {
    const refresh = () => setRows(items.filter((item) => item.ready));
    refresh();
  }, [items]);
  return <button onClick={() => setRows([])}>{rows.length}</button>;
}

export function DeferredQueue({ items }) {
  const [rows, setRows] = useQueueState([]);
  useQueueEffect(() => {
    const refresh = async () => {
      await Promise.resolve();
      setRows(items.filter((item) => item.ready));
    };
    void refresh();
  }, [items]);
  return <output>{rows.length}</output>;
}
`;
  const file = "effects-fixture.tsx";
  await writeFile(join(ROOT, file), source);
  const result = spawnSync(
    process.execPath,
    ["node_modules/oxlint/bin/oxlint", "-c", "effects.config.mjs", "--format=json", "--fix", file],
    { cwd: ROOT, encoding: "utf8", timeout: 30_000 },
  );
  expect(result.error).toBeUndefined();
  expect(result.status, result.stderr).toBe(1);
  const { diagnostics } = JSON.parse(result.stdout) as {
    diagnostics: { code: string; severity: string; labels: { span: { line: number } }[] }[];
  };
  expect(diagnostics.sort((left, right) => left.labels[0]!.span.line - right.labels[0]!.span.line).map(({ code, severity, labels }) => ({
    code,
    severity,
    source: source.split("\n")[labels[0]!.span.line - 1]?.trim(),
  }))).toEqual([
    { code: "effects(no-derived-state)", severity: "error", source: "refresh(); // The local helper reaches the setter during the effect." },
    { code: "react(set-state-in-effect)", severity: "error", source: "setRows(items.filter((item) => item.ready)); // Native diagnostic." },
  ]);
  expect(await readFile(join(ROOT, file), "utf8")).toBe(source);
});

it("explains how to adjust state outside the effect and skips deferred setters", async () => {
  await writeFile(
    join(ROOT, "adjust.config.mjs"),
    `export default {plugins:[], categories:{correctness:"off"},
jsPlugins:[{name:"effects",specifier:"@sarj/eslint-plugin/effects"}],
rules:{"effects/no-adjust-state-on-prop-change":"error"}};`,
  );
  const source = `import { useEffect, useState } from "react";
import { bus } from "./bus";

export function Player({ url }) {
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const listen = () => bus.on(url, () => setLoading(false));
    const listenAndDiscard = () => { void bus.on(url, () => setLoading(false)); };
    const reset = () => setLoading(true);
    const resetLater = (value = setLoading(true)) => value;
    listen();
    listenAndDiscard();
    reset(); // Synchronous helper.
    resetLater(); // Synchronous default value.
  }, [url]);
  return <output>{String(loading)}</output>;
}
`;
  const file = "adjust-fixture.tsx";
  await writeFile(join(ROOT, file), source);
  const result = spawnSync(
    process.execPath,
    ["node_modules/oxlint/bin/oxlint", "-c", "adjust.config.mjs", "--format=json", file],
    { cwd: ROOT, encoding: "utf8", timeout: 30_000 },
  );
  expect(result.error).toBeUndefined();
  const { diagnostics } = JSON.parse(result.stdout) as {
    diagnostics: { message: string; labels: { span: { line: number } }[] }[];
  };
  expect(diagnostics.map(({ labels }) => source.split("\n")[labels[0]!.span.line - 1]?.trim())).toEqual([
    "reset(); // Synchronous helper.",
    "resetLater(); // Synchronous default value.",
  ]);
  expect(diagnostics[0]?.message).toBe(
    "This effect updates `loading` in response to `url`. Derive it during render or guard a render-time adjustment by comparing the dependencies with their previous values. Keep external synchronization in the effect.",
  );
});

it("reports form and reducer state passed to a parent as live state, not as data to fetch", async () => {
  await writeFile(
    join(ROOT, "parent.config.mjs"),
    `export default {plugins:[], categories:{correctness:"off"},
jsPlugins:[{name:"effects",specifier:"@sarj/eslint-plugin/effects"}],
rules:{"effects/no-pass-data-to-parent":"error","effects/no-pass-live-state-to-parent":"error"}};`,
  );
  const source = `import { useEffect, useReducer, useState } from "react";
import { useForm as useLocalForm } from "react-hook-form";
import { useForm } from "./remote-form";
import { useRow } from "./use-row";

export function Editor({ onChange }) {
  const form = useLocalForm();
  const { isDirty } = form.formState;
  const remote = useForm();
  const [saving] = useState(false);
  const [draft] = useReducer(String, "");
  const row = useRow();
  useEffect(() => { onChange(isDirty); }, [isDirty, onChange]);
  useEffect(() => { onChange(isDirty || saving); }, [isDirty, onChange, saving]);
  useEffect(() => { onChange(draft); }, [draft, onChange]);
  useEffect(() => { onChange(row); }, [onChange, row]);
  useEffect(() => { onChange(remote); }, [onChange, remote]);
  useEffect(() => { onChange({ draft, row }); }, [draft, onChange, row]);
  return <output>{draft}</output>;
}
`;
  const file = "parent-fixture.tsx";
  await writeFile(join(ROOT, file), source);
  const result = spawnSync(
    process.execPath,
    ["node_modules/oxlint/bin/oxlint", "-c", "parent.config.mjs", "--format=json", file],
    { cwd: ROOT, encoding: "utf8", timeout: 30_000 },
  );
  expect(result.error).toBeUndefined();
  const { diagnostics } = JSON.parse(result.stdout) as {
    diagnostics: { code: string; message: string; labels: { span: { line: number } }[] }[];
  };
  const reports = diagnostics.map(({ code, labels, message }) =>
    [labels[0]!.span.line, code, /(?:lift|load or compute) (.+) (?:to|in) the parent/u.exec(message)?.[1]]);
  expect(reports.toSorted((left, right) => String(left).localeCompare(String(right)))).toEqual([
    [13, "effects(no-pass-live-state-to-parent)", "`form`"],
    [14, "effects(no-pass-live-state-to-parent)", "`saving`"],
    [15, "effects(no-pass-live-state-to-parent)", "`draft`"],
    [16, "effects(no-pass-data-to-parent)", "`row`"],
    [17, "effects(no-pass-data-to-parent)", "`remote`"],
    [18, "effects(no-pass-data-to-parent)", "`row`"],
    [18, "effects(no-pass-live-state-to-parent)", "`draft`"],
  ]);
});

it("reports callbacks that hand values to a parent, not methods of a prop value", async () => {
  await writeFile(
    join(ROOT, "callback.config.mjs"),
    `export default {plugins:[], categories:{correctness:"off"},
jsPlugins:[{name:"effects",specifier:"@sarj/eslint-plugin/effects"}],
rules:{"effects/no-pass-data-to-parent":"error","effects/no-pass-live-state-to-parent":"error"}};`,
  );
  const source = `import { useEffect, useState } from "react";
import { useRow } from "./use-row";

export function Tour({ form, latest, map, onRow, rows }) {
  const row = useRow();
  const [step] = useState(0);
  useEffect(() => { document.title = rows.indexOf(row); }, [row, rows]);
  useEffect(() => { document.title = rows?.at(step); }, [rows, step]);
  useEffect(() => { map.extend(row); }, [map, row]);
  useEffect(() => { onRow(row); }, [onRow, row]); // Direct callback.
  useEffect(() => { form.setValue("row", row); }, [form, row]); // Setter on a prop.
  useEffect(() => { latest.current(step); }, [latest, step]); // Callback in a ref.
}
export function Save(props) {
  const row = useRow();
  useEffect(() => { props.save(row); }, [props, row]); // Method of the props object.
}
`;
  const file = "callback-fixture.tsx";
  await writeFile(join(ROOT, file), source);
  const result = spawnSync(
    process.execPath,
    ["node_modules/oxlint/bin/oxlint", "-c", "callback.config.mjs", "--format=json", file],
    { cwd: ROOT, encoding: "utf8", timeout: 30_000 },
  );
  expect(result.error).toBeUndefined();
  const { diagnostics } = JSON.parse(result.stdout) as {
    diagnostics: { labels: { span: { line: number } }[] }[];
  };
  expect(diagnostics.map(({ labels }) => labels[0]!.span.line).toSorted((left, right) => left - right))
    .toEqual([10, 11, 12, 16]);
});

it("executes the opt-in Next rule from the fresh package under the ESLint import guard", async () => {
  await writeFile(
    join(ROOT, "next.config.mjs"),
    `import "./guard.mjs";
export default {categories:{correctness:"off"},env:{browser:true},
jsPlugins:[{name:"next-js",specifier:"@sarj/eslint-plugin/next"}],
rules:{"next-js/no-location-assign-relative-destination":"error"}};`,
  );
  await writeFile(
    join(ROOT, "next.ts"),
    "const a=b; const b=a; location.assign(a); location.assign('/A'.toLowerCase());\n",
  );
  const result = spawnSync(
    process.execPath,
    ["node_modules/oxlint/bin/oxlint", "-c", "next.config.mjs", "--format=json", "next.ts"],
    {
      cwd: ROOT,
      encoding: "utf8",
      timeout: 30_000,
    },
  );
  expect(result.error).toBeUndefined();
  expect(result.status, result.stderr).toBe(1);
  const output = JSON.parse(result.stdout) as {
    diagnostics: { code: string; filename: string; message: string }[];
  };
  expect(output.diagnostics).toHaveLength(1);
  expect(output.diagnostics[0]).toMatchObject({
    code: "next-js(no-location-assign-relative-destination)",
    filename: "next.ts",
  });
  expect(output.diagnostics[0]?.message).toContain("Do not use `location.assign()`");
});

it("runs opt-in Unicorn HTTPS and switch rules with findings and fixes under the import guard", async () => {
  expect(MANAGED.rules).not.toHaveProperty("unicorn-js/prefer-https");
  expect(MANAGED.rules).not.toHaveProperty("unicorn-js/prefer-switch");
  await writeFile(
    join(ROOT, "unicorn.config.mjs"),
    `import "./guard.mjs";
export default {categories:{correctness:"off"},
jsPlugins:[{name:"unicorn-policy",specifier:"@sarj/eslint-plugin/unicorn"}],
rules:{"unicorn-policy/prefer-https":"error","unicorn-policy/prefer-switch":"error"}};`,
  );
  await writeFile(
    join(ROOT, "unicorn.ts"),
    `const url = "http://api.github.com/path";
function choose(value: number) {
  if (value === 1) return "one";
  else if (value === 2) return "two";
  else if (value === 3) return "three";
  return "other";
}
const secure = "https://api.github.com/path";
const namespace = "http://www.w3.org/2000/svg";
const local = "http://localhost:3000";
function short(value: number) { if(value === 1) return 1; else if(value === 2) return 2; }
`,
  );
  const result = spawnSync(
    process.execPath,
    [
      "--import=./guard.mjs",
      "node_modules/oxlint/bin/oxlint",
      "-c",
      "unicorn.config.mjs",
      "--format=json",
      "unicorn.ts",
    ],
    { cwd: ROOT, encoding: "utf8", timeout: 30_000 },
  );
  expect(result.error).toBeUndefined();
  expect(result.status, result.stderr).toBe(1);
  const output = JSON.parse(result.stdout) as { diagnostics: { code: string }[] };
  expect(output.diagnostics.map((item) => item.code).sort()).toEqual([
    "unicorn-policy(prefer-https)",
    "unicorn-policy(prefer-switch)",
  ]);
  command(process.execPath, [
    "--import=./guard.mjs",
    "node_modules/oxlint/bin/oxlint",
    "-c",
    "unicorn.config.mjs",
    "--fix",
    "unicorn.ts",
  ]);
  const fixed = await readFile(join(ROOT, "unicorn.ts"), "utf8");
  expect(fixed).toContain('"https://api.github.com/path"');
  expect(fixed).toContain("switch (value)");
  expect(fixed).toContain('"http://www.w3.org/2000/svg"');
  command(process.execPath, [
    "--import=./guard.mjs",
    "node_modules/oxlint/bin/oxlint",
    "-c",
    "unicorn.config.mjs",
    "unicorn.ts",
  ]);
});

it("converges spread and regexp autofixes with the managed formatter", async () => {
  await writeFile(
    join(ROOT, "new-fixes.config.mjs"),
    `${GUARD}
export default {
  categories: {correctness: "off"},
  jsPlugins: [{name: "unicorn-policy", specifier: "@sarj/eslint-plugin/unicorn"}],
  rules: {"unicorn-policy/require-spread-parentheses": "error", "unicorn-policy/prefer-regexp-exec": "error"}
};`,
  );
  await writeFile(
    join(ROOT, "new-fixes.ts"),
    'export function combine(enabled: boolean, overrides: Record<string, string>) { return { ...enabled && overrides }; }\nexport const match = "abc".match(/b/);\n',
  );
  const fix = ["--import=./guard.mjs", "node_modules/oxlint/bin/oxlint", "-c", "new-fixes.config.mjs", "--fix", "new-fixes.ts"];
  command(process.execPath, fix);
  command(process.execPath, ["node_modules/oxfmt/bin/oxfmt", "new-fixes.ts"]);
  const fixed = await readFile(join(ROOT, "new-fixes.ts"), "utf8");
  expect(fixed).toContain("...(enabled && overrides)");
  expect(fixed).toContain('/b/.exec("abc")');
  command(process.execPath, fix);
  expect(await readFile(join(ROOT, "new-fixes.ts"), "utf8")).toBe(fixed);
  command(process.execPath, ["node_modules/oxfmt/bin/oxfmt", "new-fixes.ts"]);
  expect(await readFile(join(ROOT, "new-fixes.ts"), "utf8")).toBe(fixed);
});
