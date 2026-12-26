/**
 * @fileoverview prefer-zod-email-field — Validate email-named Zod fields with z.email() or a named email schema.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import {
  ZOD_FIELD_WRAPPERS, type ZodMethod, unwrapZodFieldWrappers, zodExtensionShape, zodFactory, zodObjectFields,
  zodObjectShape, zodSchemaChain,
} from "./_zod-schema.js";

const NAME = "prefer-zod-email-field";
const SUMMARY = "Validate email-named Zod fields with z.email() or a named email schema.";
const EMAIL_FIELD = /^email(?:Address|_address)?$|(?:Email|_email)(?:Address|_address)?$|(?:^|_)EMAIL(?:_ADDRESS)?$/u;
const EMAIL_LIST_FIELD =
  /^emails$|^email(?:Addresses|_addresses)$|(?:Email|_email)(?:s|Addresses|_addresses)$|(?:^|_)EMAIL(?:S|_ADDRESSES)$/u;
const EMAIL_TEXT = /email/iu;
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);
const LENGTH_CHECKS = ["length", "max", "min", "nonempty"] as const;
const PLAIN_STRING_CHECKS: ReadonlySet<string> = new Set([
  ...ZOD_FIELD_WRAPPERS, ...LENGTH_CHECKS, "normalize", "toLowerCase", "toUpperCase", "trim",
]);
const PLAIN_ARRAY_CHECKS: ReadonlySet<string> = new Set([...ZOD_FIELD_WRAPPERS, ...LENGTH_CHECKS, "size"]);
const LENGTH_CHECK_FACTORIES = ["length", "maxLength", "minLength"] as const;
const PLAIN_STRING_CHECK_FACTORIES: ReadonlySet<string> = new Set([
  ...LENGTH_CHECK_FACTORIES, "normalize", "toLowerCase", "toUpperCase", "trim",
]);
const PLAIN_LIST_CHECK_FACTORIES: ReadonlySet<string> = new Set([
  ...LENGTH_CHECK_FACTORIES, "maxSize", "minSize", "size",
]);
const CHECK_METHODS: ReadonlySet<string> = new Set(["check", "with"]);
const EXTENSION_FACTORIES: ReadonlySet<string> = new Set(["extend", "safeExtend"]);
const LIST_FACTORIES: ReadonlySet<string> = new Set(["array", "set"]);

type EmailFieldKind = "list" | "single";

function emailFieldKind(name: string): EmailFieldKind | null {
  if (EMAIL_FIELD.test(name)) return "single";
  return EMAIL_LIST_FIELD.test(name) ? "list" : null;
}

/** Whether a `.check(...)` or `.with(...)` call, which is how Zod Mini adds checks, passes only checks named in `allowed`. */
function hasOnlyPlainChecks(
  call: ESTree.CallExpression, allowed: ReadonlySet<string>, source: Readonly<SourceCode>,
): boolean {
  return call.arguments.every((argument) => {
    if (argument.type === "SpreadElement") return false;
    const check = unwrapExpression(argument);
    return check.type === "CallExpression" && allowed.has(zodFactory(check.callee, source) ?? "");
  });
}

function plainStringMethods(methods: readonly ZodMethod[], source: Readonly<SourceCode>): boolean {
  return methods.every(({ name, call }) => CHECK_METHODS.has(name)
    ? hasOnlyPlainChecks(call, PLAIN_STRING_CHECK_FACTORIES, source)
    : name !== "brand" && PLAIN_STRING_CHECKS.has(name));
}

function isPlainString(value: Node, source: Readonly<SourceCode>): boolean {
  const chain = zodSchemaChain(unwrapZodFieldWrappers(value, source), source);
  return chain !== null && STRING_FACTORIES.has(chain.factory) && plainStringMethods(chain.methods, source);
}

function isPlainStringList(value: Node, source: Readonly<SourceCode>): boolean {
  const chain = zodSchemaChain(unwrapZodFieldWrappers(value, source), source);
  if (chain === null) return false;
  if (LIST_FACTORIES.has(chain.factory)) {
    const [element] = chain.base.arguments;
    return element !== undefined && element.type !== "SpreadElement" &&
      plainListMethods(chain.methods, source) && isPlainString(element, source);
  }
  const split = chain.methods.findIndex(({ name }) => name === "array");
  return split !== -1 && STRING_FACTORIES.has(chain.factory) &&
    plainStringMethods(chain.methods.slice(0, split), source) &&
    plainListMethods(chain.methods.slice(split + 1), source);
}

function plainListMethods(methods: readonly ZodMethod[], source: Readonly<SourceCode>): boolean {
  return methods.every(({ name, call }) => CHECK_METHODS.has(name)
    ? hasOnlyPlainChecks(call, PLAIN_LIST_CHECK_FACTORIES, source)
    : name !== "brand" && PLAIN_ARRAY_CHECKS.has(name));
}

/** The shape of an object schema, a `.extend({...})` call or a standalone `z.extend(Base, {...})` call. */
function emailShape(call: ESTree.CallExpression, source: Readonly<SourceCode>): ESTree.ObjectExpression | null {
  const first = objectArgument(call, 0);
  if (first !== null) return namesEmailField(first) ? zodObjectShape(call, source) ?? zodExtensionShape(call) : null;
  const second = objectArgument(call, 1);
  if (second === null || call.optional || !namesEmailField(second)) return null;
  return EXTENSION_FACTORIES.has(zodFactory(call.callee, source) ?? "") ? second : null;
}

function objectArgument(call: ESTree.CallExpression, index: number): ESTree.ObjectExpression | null {
  const argument = call.arguments[index];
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
        const shape = emailShape(node, context.sourceCode);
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
