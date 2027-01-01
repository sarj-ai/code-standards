/** @fileoverview next-component-names-its-role — name the component a Next App Router file exports after the part it plays. */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { runtimeExports } from "../utils/runtime-exports.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";
import { isNextAppComponent } from "./_is-framework-entrypoint.js";

const NAME = "next-component-names-its-role";

interface Role {
  readonly suffix: string;
  readonly pattern: RegExp;
}

// `default.tsx` is left out: it usually shows the page or nothing, so its role has no one name.
const ROLES: ReadonlyMap<string, Role> = new Map([
  ["page", { suffix: "Page", pattern: /Page$/u }],
  ["layout", { suffix: "Layout", pattern: /Layout$/u }],
  ["template", { suffix: "Template", pattern: /Template$/u }],
  ["loading", { suffix: "Loading", pattern: /Loading$/u }],
  ["error", { suffix: "Error", pattern: /Error(?:Boundary|Page)?$/u }],
  ["global-error", { suffix: "Error", pattern: /Error(?:Boundary|Page)?$/u }],
  ["not-found", { suffix: "NotFound", pattern: /NotFound(?:Page)?$/u }],
  ["forbidden", { suffix: "Forbidden", pattern: /Forbidden(?:Page)?$/u }],
  ["unauthorized", { suffix: "Unauthorized", pattern: /Unauthorized(?:Page)?$/u }],
]);

function basename(filename: string): string {
  return filename.replaceAll("\\", "/").split("/").at(-1) ?? "";
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Name the component of a Next App Router file after the role Next gives it.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      role: "Next renders this export of `{{file}}` as the route's {{role}}, but `{{name}}` does not say so. End its name in `{{suffix}}`, such as `{{suggestion}}`.",
      taken: "Next renders this export of `{{file}}` as the route's {{role}}, but `{{name}}` does not say so. End its name in `{{suffix}}`. `{{suggestion}}` is already used in this file, so choose another name.",
      shadow: "`Error` hides the built-in `Error` in this file, so `new Error()` here would call the component. Name it for what it covers, such as `AppError`.",
    },
  },
  createOnce(context) {
    return {
      "Program:exit"(program: ESTree.Program): void {
        const file = basename(context.filename);
        const stem = file.replace(/\.[jt]sx?$/u, "");
        const role = ROLES.get(stem);
        if (role === undefined || isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return;
        const component = runtimeExports(program).exports.find((item) => item.key === "default");
        if (component === undefined) return;
        const { name } = component;
        const shadowsError = name === "Error" && role.suffix === "Error";
        if (role.pattern.test(name) && !shadowsError || !isNextAppComponent(context.filename)) return;
        const node = "id" in component.node && component.node.id != null ? component.node.id : component.node;
        if (shadowsError) {
          context.report({ node, messageId: "shadow" });
          return;
        }
        const suggestion = `${name.charAt(0).toUpperCase()}${name.slice(1)}${role.suffix}`;
        context.report({ node, messageId: hasIdentifierNamed(context.sourceCode, suggestion) ? "taken" : "role", data: { file, name, role: stem, suffix: role.suffix, suggestion } });
      },
    };
  },
});
