/** @fileoverview no-deprecated-zod-v3-api — report deprecated Zod v3 chained APIs replaced by Zod v4 native idioms. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { zodFactory, zodSchemaChain, type ZodMethod } from "./_zod-schema.js";

const NAME = "no-deprecated-zod-v3-api";

const STRING_FORMAT_REPLACEMENTS: Readonly<Record<string, string>> = {
  email: "z.email()",
  url: "z.url()",
  uuid: "z.uuid()",
  datetime: "z.iso.datetime()",
};

const OBJECT_FACTORIES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject"]);
const NONEMPTY_FACTORIES: ReadonlySet<string> = new Set(["array", "string"]);
const OBJECT_METHOD_REPLACEMENTS: Readonly<Record<string, string>> = {
  strict: "z.strictObject(...)",
  passthrough: "z.looseObject(...)",
  merge: ".extend(other.shape)",
};

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Use Zod v4 native top-level formats, object factories, `.min(1)`, and `error` instead of deprecated Zod v3 APIs.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      deprecatedFormat: "Use Zod v4 native `{{replacement}}` instead of deprecated `z.string().{{method}}()`.",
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
        if (node.type === "ImportDeclaration" && node.importKind !== "type" && isZodModule(node.source.value)) {
          hasZodImport = true;
        }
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
  readonly messageId: "deprecatedFormat" | "deprecatedObjectMethod" | "deprecatedNonempty" | "deprecatedErrorMap";
  readonly data?: Readonly<Record<string, string>>;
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
  reportDeprecatedMethod(chain.factory, lastMethod, reportedNodes, emit);
}

function reportDeprecatedMethod(
  factory: string,
  method: ZodMethod,
  reportedNodes: Set<Node>,
  emit: (report: PendingReport) => void,
): void {
  if (reportedNodes.has(method.call)) return;
  if (factory === "string" && method.name in STRING_FORMAT_REPLACEMENTS) {
    reportedNodes.add(method.call);
    emit({
      node: method.call,
      messageId: "deprecatedFormat",
      data: { method: method.name, replacement: STRING_FORMAT_REPLACEMENTS[method.name]! },
    });
    return;
  }
  if (OBJECT_FACTORIES.has(factory) && method.name in OBJECT_METHOD_REPLACEMENTS) {
    reportedNodes.add(method.call);
    emit({
      node: method.call,
      messageId: "deprecatedObjectMethod",
      data: { method: method.name, replacement: OBJECT_METHOD_REPLACEMENTS[method.name]! },
    });
    return;
  }
  if (NONEMPTY_FACTORIES.has(factory) && method.name === "nonempty") {
    reportedNodes.add(method.call);
    emit({ node: method.call, messageId: "deprecatedNonempty" });
  }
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
