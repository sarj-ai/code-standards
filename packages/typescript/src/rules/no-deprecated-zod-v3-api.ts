/** @fileoverview no-deprecated-zod-v3-api — report deprecated Zod v3 chained APIs replaced by Zod v4 native idioms. */

import type { FixFn as ReportFix } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { zodFactory, zodSchemaChain, type ZodMethod, type ZodSchemaChain } from "./_zod-schema.js";

const NAME = "no-deprecated-zod-v3-api";

const STRING_FORMAT_TARGETS: ReadonlyMap<string, string> = new Map([
  ["email", "email"],
  ["url", "url"],
  ["emoji", "emoji"],
  ["uuid", "uuid"],
  ["uuidv4", "uuidv4"],
  ["uuidv6", "uuidv6"],
  ["uuidv7", "uuidv7"],
  ["guid", "guid"],
  ["ulid", "ulid"],
  ["nanoid", "nanoid"],
  ["cuid", "cuid"],
  ["cuid2", "cuid2"],
  ["xid", "xid"],
  ["ksuid", "ksuid"],
  ["jwt", "jwt"],
  ["base64", "base64"],
  ["base64url", "base64url"],
  ["ipv4", "ipv4"],
  ["ipv6", "ipv6"],
  ["cidrv4", "cidrv4"],
  ["cidrv6", "cidrv6"],
  ["e164", "e164"],
  ["mac", "mac"],
  ["datetime", "iso.datetime"],
  ["date", "iso.date"],
  ["time", "iso.time"],
  ["duration", "iso.duration"],
]);

const FORMAT_OPTIONS: ReadonlySet<string> = new Set([
  "alg", "hostname", "local", "normalize", "offset", "precision", "protocol",
]);

/** Methods that hand the same string schema on, so a later format call still needs a `ZodString`. */
const STRING_SCHEMA_METHODS: ReadonlySet<string> = new Set([
  "brand", "check", "clone", "describe", "endsWith", "includes", "length", "lowercase", "max", "meta", "min", "nonempty",
  "normalize", "refine", "regex", "register", "startsWith", "superRefine", "toLowerCase", "toUpperCase", "trim", "uppercase",
]);

const ZOD_V3_MODULE = "zod/v3";
const OBJECT_FACTORIES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject"]);
const NONEMPTY_FACTORIES: ReadonlySet<string> = new Set(["array", "string"]);
const OBJECT_METHOD_REPLACEMENTS: ReadonlyMap<string, string> = new Map([
  ["strict", "z.strictObject(...)"],
  ["passthrough", "z.looseObject(...)"],
  ["merge", ".extend(other.shape)"],
]);
const OBJECT_MODE_FACTORIES: ReadonlyMap<string, string> = new Map([
  ["strict", "strictObject"],
  ["passthrough", "looseObject"],
]);

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Use Zod v4 native top-level formats, `z.int()`, object factories, `.min(1)`, and `error` instead of deprecated Zod v3 APIs.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      deprecatedFormat: "Use Zod v4 native `{{replacement}}` instead of deprecated `z.string().{{method}}()`.",
      deprecatedNumberInt: "Use Zod v4 native `z.int()` instead of deprecated `z.number().int()`.",
      deprecatedObjectMethod: "Use Zod v4 `{{replacement}}` instead of deprecated `.{{method}}()` on a Zod object schema.",
      deprecatedNonempty: "Use `.min(1)` instead of deprecated `.nonempty()` in Zod v4.",
      deprecatedErrorMap: "Use the Zod v4 `error` option instead of deprecated `errorMap`.",
    },
  },
  createOnce(context) {
    let hasZodImport = false;
    const reportedNodes = new Set<Node>();
    return {
      before() {
        hasZodImport = false;
        reportedNodes.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ImportDeclaration(node: Node) {
        if (node.type !== "ImportDeclaration" || node.importKind === "type") return;
        if (isZodModule(node.source.value) && node.source.value !== ZOD_V3_MODULE) hasZodImport = true;
      },
      CallExpression(node: Node) {
        if (!hasZodImport || node.type !== "CallExpression") return;
        inspectZodCall(node, context.sourceCode, reportedNodes, (report) => {
          context.report(report);
        });
      },
    };
  },
});

interface PendingReport {
  readonly node: Node;
  readonly messageId:
    | "deprecatedFormat"
    | "deprecatedNumberInt"
    | "deprecatedObjectMethod"
    | "deprecatedNonempty"
    | "deprecatedErrorMap";
  readonly data?: Readonly<Record<string, string>>;
  readonly fix?: ReportFix;
}

function inspectZodCall(
  call: ESTree.CallExpression,
  source: Readonly<SourceCode>,
  reportedNodes: Set<Node>,
  emit: (report: PendingReport) => void,
): void {
  const factory = zodFactory(call.callee, source);
  if (factory !== null) {
    if (isZodV3Factory(call, source)) return;
    reportErrorMapOption(call, reportedNodes, emit);
    return;
  }
  const chain = zodSchemaChain(call, source);
  if (chain === null || chain.methods.length === 0 || isZodV3Factory(chain.base, source)) return;
  const lastMethod = chain.methods.at(-1);
  if (lastMethod === undefined || lastMethod.call !== call) return;
  reportErrorMapOption(call, reportedNodes, emit);
  reportDeprecatedMethod(chain, lastMethod, source, reportedNodes, emit);
}

/** Whether the factory's own binding comes from `zod/v3`, which has none of the v4 replacements. */
function isZodV3Factory(call: ESTree.CallExpression, source: Readonly<SourceCode>): boolean {
  let root = unwrapExpression(call.callee);
  while (root.type === "MemberExpression") root = unwrapExpression(root.object);
  if (root.type !== "Identifier") return false;
  const definition = findVariable(source.getScope(root), root.name)?.defs[0]?.node;
  const declaration = definition === undefined ? null : parentOf(definition);
  return declaration?.type === "ImportDeclaration" && declaration.source.value === ZOD_V3_MODULE;
}

function reportDeprecatedMethod(
  chain: ZodSchemaChain,
  method: ZodMethod,
  source: Readonly<SourceCode>,
  reportedNodes: Set<Node>,
  emit: (report: PendingReport) => void,
): void {
  if (reportedNodes.has(method.call)) return;
  const formatTarget = chain.factory === "string" ? STRING_FORMAT_TARGETS.get(method.name) : undefined;
  if (formatTarget !== undefined) {
    reportedNodes.add(method.call);
    const fix = fixDirectFactoryReplacement(chain, method.call, formatTarget, source);
    emit(
      withFix(
        {
          node: method.call,
          messageId: "deprecatedFormat",
          data: { method: method.name, replacement: `z.${formatTarget}()` },
        },
        fix,
      ),
    );
    return;
  }
  if (chain.factory === "number" && method.name === "int") {
    reportedNodes.add(method.call);
    const fix = fixDirectFactoryReplacement(chain, method.call, "int", source);
    emit(withFix({ node: method.call, messageId: "deprecatedNumberInt" }, fix));
    return;
  }
  const objectReplacement = OBJECT_FACTORIES.has(chain.factory)
    ? OBJECT_METHOD_REPLACEMENTS.get(method.name)
    : undefined;
  if (objectReplacement !== undefined) {
    reportedNodes.add(method.call);
    const fix = fixObjectModeModifier(chain, method, source);
    emit(
      withFix(
        {
          node: method.call,
          messageId: "deprecatedObjectMethod",
          data: { method: method.name, replacement: objectReplacement },
        },
        fix,
      ),
    );
    return;
  }
  if (NONEMPTY_FACTORIES.has(chain.factory) && method.name === "nonempty") {
    reportedNodes.add(method.call);
    const fix = fixNonempty(method.call, source);
    emit(withFix({ node: method.call, messageId: "deprecatedNonempty" }, fix));
  }
}

function withFix(report: PendingReport, fix: ReportFix | undefined): PendingReport {
  return fix === undefined ? report : { ...report, fix };
}

function fixDirectFactoryReplacement(
  chain: ZodSchemaChain,
  call: ESTree.CallExpression,
  target: string,
  source: Readonly<SourceCode>,
): ReportFix | undefined {
  if (chain.methods.length !== 1 || chain.base.arguments.length !== 0) return undefined;
  const member = zodNamespaceMember(chain.base);
  if (member === null || source.getCommentsInside(call).length !== 0) return undefined;
  const argsText = callArgumentsSource(call, source);
  if (argsText === null) return undefined;
  const namespace = source.getText(member.object);
  const nativeCall = `${namespace}.${target}(${argsText})`;
  // Both the returned schema type and Zod's error callback can observe the numeric base.
  if (target === "int") {
    if (member.object.type !== "Identifier") return undefined;
    const numericBase = source.getText(chain.base);
    return (fixer) => fixer.replaceText(call, `${numericBase}.check(${nativeCall})`);
  }
  // A format schema reports its own message for a missing value, and is not a `ZodString`.
  if (!call.arguments.every(isFormatOption) || needsStringSchema(call, source)) return undefined;
  return (fixer) => fixer.replaceText(call, nativeCall);
}

function isFormatOption(argument: Node): boolean {
  const options = unwrapExpression(argument);
  return options.type === "ObjectExpression" && options.properties.every((property) =>
    property.type === "Property" && FORMAT_OPTIONS.has(getPropertyName(property) ?? ""));
}

function needsStringSchema(schema: Node, source: SourceCode, seen: Set<Node> = new Set()): boolean {
  if (seen.has(schema)) return false;
  seen.add(schema);
  let current: Node = schema;
  let parent = parentOf(current);
  while (parent !== null && unwrapExpression(parent) === unwrapExpression(current)) {
    if (parent.type === "TSSatisfiesExpression" || parent.type === "TSAsExpression") return true;
    current = parent;
    parent = parentOf(current);
  }
  switch (parent?.type) {
    case "MemberExpression":
      return memberNeedsStringSchema(parent, source, seen);
    case "VariableDeclarator":
      if (parent.id.type !== "Identifier" || parent.id.typeAnnotation != null) return true;
      return findVariable(source.getScope(parent), parent.id.name)?.references.some((reference) =>
        reference.init !== true && needsStringSchema(reference.identifier, source, seen)) ?? false;
    case "Property":
    case "SpreadElement": {
      const container = parentOf(parent);
      return container !== null && needsStringSchema(container.type === "ObjectExpression" ? container : parent, source, seen);
    }
    case "ArrayExpression":
    case "ConditionalExpression":
    case "LogicalExpression":
      return needsStringSchema(parent, source, seen);
    case "PropertyDefinition":
      return parent.typeAnnotation != null;
    case "AssignmentExpression":
    case "AssignmentPattern":
    case "NewExpression":
    case "ReturnStatement":
      return true;
    case "ArrowFunctionExpression":
      return parent.returnType != null;
    case "CallExpression":
      return parent.callee.type !== "MemberExpression";
    default:
      return false;
  }
}

function memberNeedsStringSchema(member: ESTree.MemberExpression, source: SourceCode, seen: Set<Node>): boolean {
  if (member.computed || member.property.type !== "Identifier") return true;
  const { name } = member.property;
  const call = parentOf(member);
  // `SHAPE.email` passes a schema on, `schema.email()` needs a string schema.
  if (call?.type !== "CallExpression" || call.callee !== member) return needsStringSchema(member, source, seen);
  return STRING_FORMAT_TARGETS.has(name) || (STRING_SCHEMA_METHODS.has(name) && needsStringSchema(call, source, seen));
}

function fixObjectModeModifier(
  chain: ZodSchemaChain,
  method: ZodMethod,
  source: Readonly<SourceCode>,
): ReportFix | undefined {
  const replacementFactory = OBJECT_MODE_FACTORIES.get(method.name);
  if (
    chain.factory !== "object" ||
    replacementFactory === undefined ||
    chain.methods.length !== 1 ||
    method.call.arguments.length !== 0
  ) {
    return undefined;
  }
  const member = zodNamespaceMember(chain.base);
  const callee = unwrapExpression(method.call.callee);
  if (
    member === null ||
    callee.type !== "MemberExpression" ||
    source.getTokenAfter(chain.base)?.value !== "." ||
    source.getTokenAfter(callee.property)?.value !== "(" ||
    source.getCommentsInside(method.call).length !== source.getCommentsInside(chain.base).length
  ) {
    return undefined;
  }
  return (fixer) => [
    fixer.replaceText(member.property, replacementFactory),
    fixer.removeRange([chain.base.range[1], method.call.range[1]]),
  ];
}

function fixNonempty(
  call: ESTree.CallExpression,
  source: Readonly<SourceCode>,
): ReportFix | undefined {
  if (
    call.arguments.length > 1 ||
    call.arguments[0]?.type === "SpreadElement"
  ) {
    return undefined;
  }
  const callee = unwrapExpression(call.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.optional ||
    source.getTokenAfter(callee.property)?.value !== "(" ||
    source.getCommentsInside(call).length !== source.getCommentsInside(callee.object).length
  ) {
    return undefined;
  }
  const argsText = callArgumentsSource(call, source);
  if (argsText === null) return undefined;
  const replacement = argsText.trim() === "" ? "min(1)" : `min(1, ${argsText})`;
  return (fixer) => fixer.replaceTextRange([callee.property.range[0], call.range[1]], replacement);
}

function zodNamespaceMember(base: ESTree.CallExpression): ESTree.MemberExpression | null {
  const callee = unwrapExpression(base.callee);
  return callee.type === "MemberExpression" && !callee.computed && !callee.optional ? callee : null;
}

function callArgumentsSource(call: ESTree.CallExpression, source: Readonly<SourceCode>): string | null {
  if (call.arguments.length === 0) return "";
  const openParen = source.getTokenAfter(call.callee);
  if (openParen?.value !== "(") return null;
  return source.text.slice(openParen.range[1], call.range[1] - 1);
}

function reportErrorMapOption(
  call: ESTree.CallExpression,
  reportedNodes: Set<Node>,
  emit: (report: PendingReport) => void,
): void {
  for (const argument of call.arguments) {
    if (argument.type === "SpreadElement") continue;
    const unwrapped = unwrapExpression(argument);
    if (unwrapped.type !== "ObjectExpression") continue;
    for (const property of unwrapped.properties) {
      if (
        property.type === "Property" &&
        !property.computed &&
        getPropertyName(property) === "errorMap" &&
        !reportedNodes.has(property)
      ) {
        reportedNodes.add(property);
        emit({ node: property, messageId: "deprecatedErrorMap" });
      }
    }
  }
}
