/**
 * @fileoverview no-renamed-zod-brand — one Zod brand per identifier domain.
 *
 * `z.string().brand<"PanelOrganizationId">()` next to an existing `OrganizationId` brand gives the same organization id
 * a second nominal type, usually to satisfy an identifier rule inside one component. Values of the two brands no longer
 * flow into each other, so every hop re-parses a raw string, and the copy can validate less than the original. The rule
 * reports a brand named `<Qualifier><Brand>` for another declared brand when a property or parameter of this file named
 * after that brand (`organizationId`) carries the renamed one.
 */

import { relative } from "node:path";

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { brandIndex, declarations } from "./no-redeclared-zod-brand.js";

const NAME = "no-renamed-zod-brand";
const IDENTIFIER_BRAND = /^[A-Z][a-z]\w*Ids?$/u;
const QUALIFIER = /^[A-Z]/u;

interface Renamed {
  readonly name: string;
  readonly base: string;
  readonly field: string;
}

/** The longest declared identifier brand that `name` ends with after a capitalised qualifier. */
function renamedBase(name: string, brands: Iterable<string>): string | null {
  let found: string | null = null;
  for (const brand of brands) {
    if (!IDENTIFIER_BRAND.test(brand) || brand.length >= name.length || !name.endsWith(brand)) continue;
    if (QUALIFIER.test(name) && (found === null || brand.length > found.length)) found = brand;
  }
  return found;
}

function escape(text: string): string {
  return text.replaceAll(/[$]/gu, "\\$");
}

/** A same-line `field: …Name…` or `field?: …` property, parameter or schema entry whose type or value names the brand. */
function carriesBrand(text: string, field: string, names: readonly string[]): boolean {
  const alternatives = names.map(escape).join("|");
  return new RegExp(`(?<![\\w$.])${field}\\??\\s*:[^,;\\n]*(?<![\\w$])(?:${alternatives})(?![\\w$])`, "u").test(text);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Reuse an identifier's Zod brand instead of declaring a qualified copy of it.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      renamedBrand:
        "Brand \"{{name}}\" renames the \"{{base}}\" identifier (`{{field}}` carries it here), so values of the two brands only meet through a re-parse. Import the `{{base}}` schema instead of declaring a new brand.",
    },
  },
  createOnce(context) {
    const pending = new Map<number, Renamed>();
    return {
      before() {
        pending.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if (!text.includes(".brand<") || relative(context.cwd, context.filename).startsWith("..") || isTestFile(file) || isGeneratedFile(file, text)) return false;
        const known = [...brandIndex(context.cwd).byBrand.keys()];
        for (const own of declarations(text, context.filename)) {
          const base = renamedBase(own.name, known);
          if (base === null) continue;
          const field = `${base.charAt(0).toLowerCase()}${base.slice(1)}`;
          const names = [own.name, `${own.name}Schema`, ...(own.binding === null ? [] : [own.binding])];
          if (carriesBrand(text, field, names)) pending.set(own.start, { name: own.name, base, field });
        }
        return pending.size > 0;
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const renamed = pending.get(callee.property.range[0]);
        if (renamed !== undefined) context.report({ node: callee.property, messageId: "renamedBrand", data: { ...renamed } });
      },
    };
  },
});
