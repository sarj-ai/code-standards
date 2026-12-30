/**
 * @fileoverview no-restated-extended-schema-type — derive an extended Zod schema's type from its base.
 *
 * `const Detail: z.ZodObject<{ …every base field…, extra }> = Base.extend({ extra })` compiles after a field is added
 * to `Base` alone. The schema then parses that field, but the annotation, and every type inferred from it, lacks it.
 * The rule reports such an annotation when `Base` carries its own literal annotation in the same module.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { zodImportName } from "./_zod-schema.js";
import { isModuleLevelConst } from "./prefer-zod-infer.js";

const NAME = "no-restated-extended-schema-type";
const EXTENSION_METHODS: ReadonlySet<string> = new Set(["extend", "safeExtend"]);
const MIN_REPEATED_FIELDS = 2;

interface AnnotatedShape {
  readonly literal: ESTree.TSTypeLiteral;
  /** Each field's type as its tokens, so formatting does not matter. */
  readonly fields: ReadonlyMap<string, string>;
}

/** The fields of `const X: z.ZodObject<{ … }>` at module level, or null when any member is not a plain required field. */
function annotatedShape(node: ESTree.VariableDeclarator, source: Readonly<SourceCode>): AnnotatedShape | null {
  if (!isModuleLevelConst(node) || node.id.type !== "Identifier") return null;
  const type = node.id.typeAnnotation?.typeAnnotation;
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "TSQualifiedName" ||
    type.typeName.right.name !== "ZodObject" || zodImportName(type.typeName.left, source) !== "z") return null;
  const literal = type.typeArguments?.params.length === 1 ? type.typeArguments.params[0] : undefined;
  if (literal?.type !== "TSTypeLiteral") return null;
  const fields = new Map<string, string>();
  for (const member of literal.members) {
    if (member.type !== "TSPropertySignature" || member.computed || member.optional || member.typeAnnotation === null) return null;
    const name = member.key.type === "Identifier" ? member.key.name : staticString(member.key);
    if (name === null) return null;
    fields.set(name, source.getTokens(member.typeAnnotation.typeAnnotation).map((token) => token.value).join(" "));
  }
  return { literal, fields };
}

/** The base schema and the added field names of `Base.extend({ … })`, or null when either is not written out. */
function extension(node: ESTree.VariableDeclarator, source: Readonly<SourceCode>) {
  const call = node.init;
  if (call?.type !== "CallExpression" || call.arguments.length !== 1 || call.callee.type !== "MemberExpression" ||
    call.callee.object.type !== "Identifier") return null;
  const method = getPropertyName(call.callee);
  const [added] = call.arguments;
  if (method === null || !EXTENSION_METHODS.has(method) || added?.type !== "ObjectExpression") return null;
  const base = stableConstInitializer(source, call.callee.object);
  const names = added.properties.map(fieldName);
  return base === null || names.includes(null) ? null : { base: base.declaration, method, baseName: call.callee.object.name, added: new Set(names) };
}

function fieldName(property: Node): string | null {
  return property.type === "Property" ? getPropertyName(property) : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Derive an extended Zod schema's type from its base instead of writing the base fields again.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      restatedFields: "This type writes out the fields of `{{base}}` again, so a field added to `{{base}}` would be parsed but missing from the type. Use `z.ZodObject<z.core.util.Extend<typeof {{base}}.shape, { … }>>` and list only the fields that `.{{method}}()` adds.",
      missingFields: "This type writes out the fields of `{{base}}` again but leaves out {{missing}}, which the schema still parses. Use `z.ZodObject<z.core.util.Extend<typeof {{base}}.shape, { … }>>` and list only the fields that `.{{method}}()` adds.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        const text = context.sourceCode.text;
        if (!text.includes("zod") || !text.includes("ZodObject") || !/\b(?:e|safeE)xtend\b/u.test(text) || text.includes("zod/v3") ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const source = context.sourceCode;
        const extended = extension(node, source);
        if (extended === null) return;
        const own = annotatedShape(node, source);
        const base = annotatedShape(extended.base, source);
        if (own === null || base === null || source.getCommentsInside(own.literal).length > 0) return;
        const inherited = [...base.fields].filter(([name]) => !extended.added.has(name));
        const missing = inherited.filter(([name]) => !own.fields.has(name)).map(([name]) => `\`${name}\``);
        const repeated = inherited.filter(([name, type]) => own.fields.get(name) === type).length;
        if (repeated < MIN_REPEATED_FIELDS || repeated + missing.length !== inherited.length) return;
        context.report({
          node: own.literal,
          messageId: missing.length === 0 ? "restatedFields" : "missingFields",
          data: { base: extended.baseName, method: extended.method, missing: missing.join(", ") },
        });
      },
    };
  },
});
