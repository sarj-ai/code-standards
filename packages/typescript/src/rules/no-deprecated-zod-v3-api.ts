/** @fileoverview no-deprecated-zod-v3-api — report deprecated Zod v3 chained APIs replaced by Zod v4 native idioms. */

import type { Fix, Fixer } from "@oxlint/plugins";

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
    let reports: PendingReport[] = [];
    return {
      before() {
        hasZodImport = false;
        reportedNodes.clear();
        reports = [];
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ImportDeclaration(node: Node) {
        if (node.type === "ImportDeclaration" && node.importKind !== "type" && isZodModule(node.source.value)) {
          hasZodImport = true;
        }
      },
      CallExpression(node: Node) {
        if (!hasZodImport || node.type !== "CallExpression") return;
        inspectZodCall(node, context.sourceCode, reportedNodes, (report) => {
          reports.push(report);
        });
      },
      "Program:exit"() {
        const compose = reports.length > 1 && canComposeFixes(context.sourceCode);
        for (const report of reports) {
          context.report(compose ? withNestedObjectFix(report, reports) : report);
        }
      },
    };
  },
});

type ReportFix = (fixer: Fixer) => Fix | Fix[];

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

function canComposeFixes(source: SourceCode): boolean {
  // A composite edit must not independently apply a disabled nested report.
  const { directives, problems } = source.getDisableDirectives();
  return directives.length === 0 && problems.length === 0;
}

function withNestedObjectFix(report: PendingReport, reports: readonly PendingReport[]): PendingReport {
  const fix = report.fix;
  if (report.messageId !== "deprecatedObjectMethod" || fix === undefined) return report;
  const nested = reports.filter((candidate) =>
    candidate !== report && candidate.fix !== undefined &&
    candidate.node.range[0] > report.node.range[0] && candidate.node.range[1] < report.node.range[1],
  );
  if (nested.length === 0 || nested.some((candidate) =>
    candidate.messageId !== "deprecatedNumberInt" || !isDirectIntegerField(candidate.node, report.node),
  )) return report;
  return {
    ...report,
    fix: (fixer) => {
      const own = fix(fixer);
      const edits = [...(Array.isArray(own) ? own : [own]), ...nested.flatMap((candidate) => candidate.fix?.(fixer) ?? [])];
      edits.sort((left, right) => left.range[0] - right.range[0]);
      // The engine merges a diagnostic's edits into a single span. Include the
      // nested fixes only when all their actual replacements are disjoint.
      return edits.some((edit, index) => index > 0 && edit.range[0] < (edits[index - 1]?.range[1] ?? 0)) ? own : edits;
    },
  };
}

/** A direct field of this object, optionally followed by numeric literal bounds. */
function isDirectIntegerField(node: Node, objectMode: Node): boolean {
  if (node.type !== "CallExpression" || node.arguments.length !== 0) return false;
  let expression = node;
  for (;;) {
    const access = parentOf(expression);
    if (access?.type !== "MemberExpression" || access.object !== expression) break;
    const call = parentOf(access);
    const bound = getPropertyName(access);
    if (call?.type !== "CallExpression" || call.callee !== access || call.optional || access.optional || access.computed ||
      (bound !== "min" && bound !== "max") || call.arguments.length !== 1 ||
      call.arguments[0]?.type !== "Literal" || typeof call.arguments[0].value !== "number") return false;
    expression = call;
  }
  const field = parentOf(expression);
  if (field?.type !== "Property" || field.value !== expression || field.computed || field.method || field.kind !== "init") return false;
  const shape = parentOf(field);
  if (shape?.type !== "ObjectExpression") return false;
  const base = parentOf(shape);
  if (base?.type !== "CallExpression" || base.arguments.length !== 1 || base.arguments[0] !== shape) return false;
  const member = parentOf(base);
  return member?.type === "MemberExpression" && member.object === base && parentOf(member) === objectMode;
}

function inspectZodCall(
  call: ESTree.CallExpression,
  source: Readonly<SourceCode>,
  reportedNodes: Set<Node>,
  emit: (report: PendingReport) => void,
): void {
  const factory = zodFactory(call.callee, source);
  if (factory !== null) {
    reportErrorMapOption(call, reportedNodes, emit);
    return;
  }
  const chain = zodSchemaChain(call, source);
  if (chain === null || chain.methods.length === 0) return;
  const lastMethod = chain.methods.at(-1);
  if (lastMethod === undefined || lastMethod.call !== call) return;
  reportErrorMapOption(call, reportedNodes, emit);
  reportDeprecatedMethod(chain, lastMethod, source, reportedNodes, emit);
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
    const fix = fixStringNonempty(chain, method.call, source);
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
  if (chain.methods.length !== 1 || chain.base.arguments.length !== 0 || target === "mac") return undefined;
  const member = zodNamespaceMember(chain.base, source);
  const callee = call.callee;
  if (member === null || callee.type !== "MemberExpression" || callee.computed || callee.optional ||
    source.getTokenAfter(callee)?.value !== "(" || source.getCommentsInside(call).length !== 0) return undefined;
  const argsText = callArgumentsSource(call, source);
  if (argsText === null) return undefined;
  const namespace = source.getText(member.object);
  // Zod v4 implements these methods by checking the corresponding format or
  // integer schema. Keep the receiver and its concrete schema type, as well as
  // the check's error options and the methods available later in the chain.
  return (fixer) => fixer.replaceTextRange([callee.property.range[0], call.range[1]], `check(${namespace}.${target}(${argsText}))`);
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
    method.call.arguments.length !== 0 ||
    source.getTokenAfter(chain.base)?.value !== "."
  ) {
    return undefined;
  }
  const member = zodNamespaceMember(chain.base, source);
  if (
    member === null ||
    source.getCommentsInside(method.call).length !== source.getCommentsInside(chain.base).length
  ) {
    return undefined;
  }
  return (fixer) => [
    fixer.replaceText(member.property, replacementFactory),
    fixer.removeRange([chain.base.range[1], method.call.range[1]]),
  ];
}

function fixStringNonempty(
  chain: ZodSchemaChain,
  call: ESTree.CallExpression,
  source: Readonly<SourceCode>,
): ReportFix | undefined {
  if (
    chain.factory !== "string" ||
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
    source.getCommentsInside(call).length !== source.getCommentsInside(callee.object).length
  ) {
    return undefined;
  }
  const argsText = callArgumentsSource(call, source);
  if (argsText === null) return undefined;
  const replacement = argsText.trim() === "" ? "min(1)" : `min(1, ${argsText})`;
  return (fixer) => fixer.replaceTextRange([callee.property.range[0], call.range[1]], replacement);
}

function zodNamespaceMember(base: ESTree.CallExpression, source: Readonly<SourceCode>): ESTree.MemberExpression | null {
  const callee = base.callee;
  if (callee.type !== "MemberExpression" || callee.computed || callee.optional) return null;
  // The replacement prints the namespace as a member receiver; erased wrappers
  // would require retaining their own parentheses and possibly their type contract.
  const namespace = callee.object;
  if (namespace.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(namespace), namespace.name);
  const definition = binding?.defs[0]?.node;
  const declaration = definition === undefined ? null : parentOf(definition);
  if (declaration?.type !== "ImportDeclaration") return null;
  // The top-level Zod v4 factories are absent from the explicit v3 entrypoint.
  return declaration.source.value === "zod" || declaration.source.value === "zod/v4" ? callee : null;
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
