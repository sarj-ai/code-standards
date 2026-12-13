/**
 * @fileoverview prefer-zod-email-field — Validate email-named Zod fields with z.email() or a named email schema.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { ZOD_FIELD_WRAPPERS, type ZodMethod, zodObjectFields, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";

const NAME = "prefer-zod-email-field";
const SUMMARY = "Validate email-named Zod fields with z.email() or a named email schema.";
const EMAIL_FIELD = /^email(?:Address|_address)?$|(?:Email|_email)(?:Address|_address)?$|(?:^|_)EMAIL(?:_ADDRESS)?$/u;
const EMAIL_LIST_FIELD =
  /^emails$|^email(?:Addresses|_addresses)$|(?:Email|_email)(?:s|Addresses|_addresses)$|(?:^|_)EMAIL(?:S|_ADDRESSES)$/u;
const EMAIL_TEXT = /email/iu;
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);
const LENGTH_CHECKS = ["length", "max", "min", "nonempty"] as const;
const PLAIN_STRING_CHECKS: ReadonlySet<string> = new Set([
  ...ZOD_FIELD_WRAPPERS, ...LENGTH_CHECKS, "toLowerCase", "toUpperCase", "trim",
]);
const PLAIN_ARRAY_CHECKS: ReadonlySet<string> = new Set([...ZOD_FIELD_WRAPPERS, ...LENGTH_CHECKS]);
const EXTENSION_METHODS: ReadonlySet<string> = new Set(["extend", "safeExtend"]);

type EmailFieldKind = "list" | "single";

function emailFieldKind(name: string): EmailFieldKind | null {
  if (EMAIL_FIELD.test(name)) return "single";
  return EMAIL_LIST_FIELD.test(name) ? "list" : null;
}

function plainMethods(methods: readonly ZodMethod[], allowed: ReadonlySet<string>): boolean {
  return methods.every(({ name }) => name !== "brand" && allowed.has(name));
}

function isPlainString(value: Node, source: Readonly<SourceCode>): boolean {
  const chain = zodSchemaChain(value, source);
  return chain !== null && STRING_FACTORIES.has(chain.factory) && plainMethods(chain.methods, PLAIN_STRING_CHECKS);
}

function isPlainStringList(value: Node, source: Readonly<SourceCode>): boolean {
  const chain = zodSchemaChain(value, source);
  if (chain === null) return false;
  if (chain.factory === "array") {
    const [element] = chain.base.arguments;
    return element !== undefined && element.type !== "SpreadElement" &&
      plainMethods(chain.methods, PLAIN_ARRAY_CHECKS) && isPlainString(element, source);
  }
  const split = chain.methods.findIndex(({ name }) => name === "array");
  return split !== -1 && STRING_FACTORIES.has(chain.factory) &&
    plainMethods(chain.methods.slice(0, split), PLAIN_STRING_CHECKS) &&
    plainMethods(chain.methods.slice(split + 1), PLAIN_ARRAY_CHECKS);
}

function objectArgument(call: ESTree.CallExpression): ESTree.ObjectExpression | null {
  const [argument] = call.arguments;
  if (argument === undefined || argument.type === "SpreadElement") return null;
  const shape = unwrapExpression(argument);
  return shape.type === "ObjectExpression" ? shape : null;
}

/** Cheap AST pre-filter: skip scope resolution unless the object literal names an email field. */
function namesEmailField(shape: ESTree.ObjectExpression): boolean {
  return shape.properties.some((property) => {
    if (property.type !== "Property" || property.computed) return false;
    const name = getPropertyName(property);
    return name !== null && emailFieldKind(name) !== null;
  });
}

function extensionShape(call: ESTree.CallExpression, shape: ESTree.ObjectExpression): ESTree.ObjectExpression | null {
  const callee = unwrapExpression(call.callee);
  if (call.optional || callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  return method !== null && EXTENSION_METHODS.has(method) ? shape : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      preferZodEmailField:
        "Validate email field `{{field}}` with `z.email()` or a named email schema instead of a plain `z.string()`.",
      preferZodEmailList:
        "Validate each address in email list `{{field}}` with `z.array(z.email())` or a named email schema instead of plain `z.string()` elements.",
    },
  },
  createOnce(context) {
    let hasZodImport = false;
    return {
      before() {
        hasZodImport = false;
        const text = context.sourceCode.text;
        if (!text.includes("zod") || !EMAIL_TEXT.test(text)) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, text);
      },
      ImportDeclaration(node: Node) {
        if (node.type === "ImportDeclaration" && node.importKind !== "type" && isZodModule(node.source.value)) {
          hasZodImport = true;
        }
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!hasZodImport) return;
        const literal = objectArgument(node);
        if (literal === null || !namesEmailField(literal)) return;
        const shape = zodObjectShape(node, context.sourceCode) ?? extensionShape(node, literal);
        if (shape === null) return;
        for (const { name, property } of zodObjectFields(shape)) {
          const kind = emailFieldKind(name);
          if (kind === "single" && isPlainString(property.value, context.sourceCode)) {
            context.report({ node: property, messageId: "preferZodEmailField", data: { field: name } });
          } else if (kind === "list" && isPlainStringList(property.value, context.sourceCode)) {
            context.report({ node: property, messageId: "preferZodEmailList", data: { field: name } });
          }
        }
      },
    };
  },
});
