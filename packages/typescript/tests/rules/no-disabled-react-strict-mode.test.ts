import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-disabled-react-strict-mode.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const validCase = (name: string, code: string, filename = "apps/web/next.config.ts") => ({
  name,
  code,
  filename,
});
const invalidCase = (name: string, code: string, filename = "apps/web/next.config.ts") => ({
  name,
  code,
  filename,
  errors: [{ messageId: "noDisabledReactStrictMode" }],
});

ruleTester().run("no-disabled-react-strict-mode", rule, {
  valid: [
    validCase("explicitly enabled", "export default { reactStrictMode: true };"),
    validCase("omitted (App Router default)", 'export default { basePath: "/app" };'),
    validCase(
      "dynamic expression",
      'export default { reactStrictMode: process.env.STRICT !== "0" };',
    ),
    validCase(
      "non-next config file",
      "export default { reactStrictMode: false };",
      "apps/web/src/config.ts",
    ),
    validCase(
      "nested property is not top-level NextConfig",
      "export default { experimental: { reactStrictMode: false } };",
    ),
    validCase(
      "spread overridden back to true",
      "const base = { reactStrictMode: false }; export default { ...base, reactStrictMode: true };",
    ),
    validCase(
      "duplicate key overridden back to true",
      "export default { reactStrictMode: false, reactStrictMode: true };",
    ),
    validCase(
      "unexported local variable",
      "const unused = { reactStrictMode: false }; export default {};",
    ),
    validCase(
      "nested helper function return inside config method",
      "export default { webpack(cfg) { return { reactStrictMode: false }; } };",
    ),
    validCase(
      "self-referential spread does not loop",
      "const cfg = { ...cfg, reactStrictMode: true }; export default cfg;",
    ),
    validCase(
      "diamond spread overridden back to true",
      "const strict = { reactStrictMode: true }; const loose = { ...strict, reactStrictMode: false }; export default { ...loose, ...strict };",
    ),
    validCase(
      "Object.assign override restores true",
      "const base = { reactStrictMode: false }; export default Object.assign({}, base, { reactStrictMode: true });",
    ),
  ],
  invalid: [
    invalidCase("direct default export object", "export default { reactStrictMode: false };"),
    invalidCase(
      "satisfies NextConfig in next.config.ts",
      'import type { NextConfig } from "next"; export default { basePath: "/app", reactStrictMode: false } satisfies NextConfig;',
    ),
    invalidCase(
      "const variable exported in next.config.mjs",
      "const nextConfig = { reactStrictMode: false }; export default nextConfig;",
      "apps/marketing/next.config.mjs",
    ),
    invalidCase(
      "quoted property key",
      'export default { "reactStrictMode": false };',
      "next.config.mts",
    ),
    invalidCase(
      "wrapped in Next.js plugins",
      "const config = { reactStrictMode: false as const }; export default withBundleAnalyzer(withHeaders(config, { silent: true }));",
    ),
    invalidCase(
      "CommonJS module.exports in next.config.js",
      "module.exports = { reactStrictMode: false };",
      "next.config.js",
    ),
    invalidCase(
      "CommonJS exports.default in next.config.cjs",
      "const cfg = { reactStrictMode: false }; exports.default = withPlugin(cfg);",
      "next.config.cjs",
    ),
    invalidCase(
      "named default re-export",
      "const nextConfig = { reactStrictMode: false }; export { nextConfig as default };",
    ),
    invalidCase(
      "arrow function config factory",
      "export default () => ({ reactStrictMode: false });",
    ),
    invalidCase(
      "function declaration config factory",
      "function createConfig() { return { reactStrictMode: false }; } export default createConfig;",
    ),
    invalidCase(
      "inherited through object spread",
      "const base = { reactStrictMode: false }; export default { ...base, basePath: '/app' };",
    ),
    invalidCase(
      "conditional branch disables strict mode",
      "export default process.env.DEV ? { reactStrictMode: false } : { reactStrictMode: true };",
    ),
    invalidCase(
      "shared spread in second conditional branch disables strict mode",
      'const base = { reactStrictMode: false }; export default process.env.PROD ? { ...base, reactStrictMode: true } : { ...base, basePath: "/dev" };',
    ),
    invalidCase(
      "invoked config factory call",
      "function createConfig() { return { reactStrictMode: false }; } export default createConfig();",
    ),
    invalidCase(
      "wrapped invoked IIFE config factory",
      "export default withBundleAnalyzer((() => ({ reactStrictMode: false }))());",
    ),
    invalidCase(
      "Object.assign keeps false",
      'const base = { reactStrictMode: false }; export default Object.assign({}, base, { basePath: "/app" });',
    ),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-disabled-react-strict-mode"])).resolves.toBeGreaterThan(
    0,
  );
});
