/**
 * @fileoverview require-request-schema-length-bounds — Require explicit max() or length() bounds on string and array fields in inbound request schemas.
 */

import {
  defineRule,
  type ESTree,
  type Identifier,
  type Node,
  type ObjectPropertyNode,
  type SourceCode,
  tsVariable,
  type TsVariable,
} from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { hasDirective } from "./_import-binding.js";
import { inputFunctionExports } from "./_input-function-exports.js";
import {
  ZOD_PARSE_METHODS,
  ZOD_STANDALONE_PARSE_FUNCTIONS,
  type ZodMethod,
  zodFactory,
  zodObjectFields,
  type ZodSchemaChain,
  zodSchemaChain,
} from "./_zod-schema.js";

const NAME = "require-request-schema-length-bounds";
const SUMMARY = "Require explicit max() or length() bounds on string and array fields in inbound request schemas.";

const INBOUND_SCHEMA_NAME = /(?:Request|Input|Body|Query|Params)Schema$/u;
const EXCLUDED_SCHEMA_NAME =
  /(?:Response|Reply|Output|Result|Receipt|Error|Failure|Webhook|Event|Upstream|External)(?:Payload|Body|Query|Params|Request|Document|Wire)?Schema$/u;
const ROUTE_FILE_RE = /(?:^|\/)route\.[cm]?[jt]sx?$/iu;
const ZOD_MODULE_SPECIFIER_RE = /\bfrom\s*['"]zod(?:\/|['"])/u;
const INBOUND_ENTRY_HINT_RE = /(?:Request|Input|Body|Query|Params)Schema\b|zValidator|request|use server/u;
const HTTP_HANDLER_NAMES: ReadonlySet<string> = new Set([
  "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS",
]);
const VALIDATOR_TARGETS: ReadonlySet<string> = new Set(["query", "json", "param", "form", "header", "cookie"]);
const REQUEST_PARTS: ReadonlySet<string> = new Set(["query", "params", "headers", "cookies"]);
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);
const WRAPPER_FACTORIES: ReadonlySet<string> = new Set([
  "optional", "nullable", "nullish", "nonoptional", "readonly", "prefault", "catch",
]);
const STRICT_OBJECT_FACTORIES: ReadonlySet<string> = new Set(["object", "strictObject"]);
const EXTENSION_METHODS: ReadonlySet<string> = new Set(["extend", "safeExtend"]);
const CHECK_BOUND_FACTORIES: ReadonlySet<string> = new Set(["length", "maxLength"]);
const LOOSE_OBJECT_METHODS: ReadonlySet<string> = new Set(["loose", "passthrough"]);
const REQUEST_READ_METHODS: ReadonlySet<string> = new Set([
  "catch", "entries", "formData", "get", "getAll", "json", "text", "toString", "trim", "values",
]);
const OBJECT_EXTRACT_METHODS: ReadonlySet<string> = new Set(["entries", "fromEntries", "keys", "values"]);
const URL_CONSTRUCTORS: ReadonlySet<string> = new Set(["URL", "URLSearchParams"]);
const NON_SCHEMA_METHODS: ReadonlySet<string> = new Set([
  "decode", "decodeAsync", "encode", "encodeAsync", "isNullable", "isOptional",
  "parse", "parseAsync", "safeDecode", "safeDecodeAsync", "safeEncode", "safeEncodeAsync",
  "safeParse", "safeParseAsync", "spa", "toJSONSchema",
]);
const WRAPPER_BOUNDING_METHODS: ReadonlySet<string> = new Set([
  "pipe", "refine", "superRefine", "transform",
]);
const BOUNDED_STRING_METHODS: ReadonlySet<string> = new Set([
  "brand", "cidr", "cuid", "cuid2", "date", "datetime", "duration", "e164", "email", "emoji",
  "httpUrl", "ip", "jwt", "length", "max", "nanoid", "pipe", "refine", "regex", "superRefine",
  "time", "transform", "ulid", "url", "uuid",
]);
const BOUNDED_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "length", "max", "pipe", "refine", "superRefine", "transform",
]);

type BoundMessageId = "unboundedString" | "unboundedArray";
type BoundReporter = (node: Node, messageId: BoundMessageId, field: string) => void;
type BoundaryFunction = ESTree.Function | ESTree.ArrowFunctionExpression;

interface BoundaryFileKind {
  readonly isRouteFile: boolean;
  readonly isServerActionFile: boolean;
}

interface ShapeCollectOptions {
  readonly allowUnions: boolean;
  readonly allowLoose: boolean;
}

interface RequestDerivationState {
  readonly paramVars: ReadonlySet<TsVariable>;
  readonly sourceCode: Readonly<SourceCode>;
  readonly seenVars: Set<TsVariable>;
  readonly awaited: boolean;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      unboundedString:
        "Inbound request field `{{field}}` uses an unbounded `z.string()`. Add `.max(...)`, `.length(...)`, or a fixed-format schema.",
      unboundedArray:
        "Inbound request field `{{field}}` uses an unbounded `z.array()`. Add `.max(...)` or `.length(...)` to bound payload size.",
    },
  },
  createOnce(context) {
    let hasZodImport = false;
    let isRouteFile = false;
    let isServerActionFile = false;
    let explicitCandidates: Node[] = [];
    let namedDeclarators: ESTree.VariableDeclarator[] = [];
    let boundaryParseCalls: ESTree.CallExpression[] = [];

    return {
      before() {
        hasZodImport = false;
        isRouteFile = false;
        isServerActionFile = false;
        explicitCandidates = [];
        namedDeclarators = [];
        boundaryParseCalls = [];
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file)) return false;
        const text = context.sourceCode.text;
        if (
          !ZOD_MODULE_SPECIFIER_RE.test(text) ||
          (!text.includes("string") && !text.includes("array")) ||
          isGeneratedFile(file, text)
        ) {
          return false;
        }
        isRouteFile = ROUTE_FILE_RE.test(scopedFilename(file));
        if (!isRouteFile && !INBOUND_ENTRY_HINT_RE.test(text)) return false;
        isServerActionFile = text.includes("use server") && hasDirective(context.sourceCode.ast, "use server");
        return undefined;
      },
      ImportDeclaration(node: Node) {
        if (node.type === "ImportDeclaration" && node.importKind !== "type" && isZodModule(node.source.value)) {
          hasZodImport = true;
        }
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (
          hasZodImport &&
          node.id.type === "Identifier" &&
          node.init !== null &&
          isNamedInboundSchemaVar(node.id.name)
        ) {
          namedDeclarators.push(node);
        }
      },
      Property(node: ObjectPropertyNode) {
        if (!hasZodImport || getPropertyName(node) !== "request") return;
        const value = unwrapExpression(node.value);
        if (value.type === "ObjectExpression") collectRequestPropertySchemas(value, false, explicitCandidates);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!hasZodImport || node.optional) return;
        const callee = unwrapExpression(node.callee);
        if (callee.type === "Identifier" && callee.name === "zValidator") {
          const [target, schema] = node.arguments;
          if (
            target !== undefined &&
            target.type !== "SpreadElement" &&
            VALIDATOR_TARGETS.has(staticString(target) ?? "") &&
            schema !== undefined &&
            schema.type !== "SpreadElement"
          ) {
            explicitCandidates.push(schema);
          }
          return;
        }
        if (isRouteFile || isServerActionFile) {
          const isMemberParse =
            callee.type === "MemberExpression" &&
            !callee.optional &&
            node.arguments.length >= 1 &&
            ZOD_PARSE_METHODS.has(getPropertyName(callee) ?? "");
          const isStandaloneParse =
            node.arguments.length >= 2 &&
            ZOD_STANDALONE_PARSE_FUNCTIONS.has(zodFactory(callee, context.sourceCode) ?? "");
          if (isMemberParse || isStandaloneParse) {
            boundaryParseCalls.push(node);
          }
        }
      },
      "Program:exit"() {
        try {
          if (!hasZodImport) return;
          if (boundaryParseCalls.length > 0) {
            collectBoundaryParseSchemas(
              boundaryParseCalls,
              context.sourceCode,
              { isRouteFile, isServerActionFile },
              explicitCandidates,
            );
          }
          if (explicitCandidates.length === 0 && namedDeclarators.length === 0) return;
          const inspectedShapes = new Set<ESTree.ObjectExpression>();
          const report: BoundReporter = (node, messageId, field) => {
            context.report({ node, messageId, data: { field } });
          };
          const explicitShapes: ESTree.ObjectExpression[] = [];
          for (const candidate of explicitCandidates) {
            collectObjectShapes(
              candidate,
              context.sourceCode,
              { allowUnions: true, allowLoose: true },
              new Set(),
              explicitShapes,
            );
          }
          for (const shape of explicitShapes) {
            inspectObjectShape(shape, context.sourceCode, inspectedShapes, report);
          }
          const namedShapes: ESTree.ObjectExpression[] = [];
          for (const declarator of namedDeclarators) {
            if (declarator.init !== null) {
              collectObjectShapes(
                declarator.init,
                context.sourceCode,
                { allowUnions: false, allowLoose: false },
                new Set(),
                namedShapes,
              );
            }
          }
          for (const shape of namedShapes) {
            inspectObjectShape(shape, context.sourceCode, inspectedShapes, report);
          }
        } finally {
          explicitCandidates.length = 0;
          namedDeclarators.length = 0;
          boundaryParseCalls.length = 0;
        }
      },
    };
  },
});

function isNamedInboundSchemaVar(name: string): boolean {
  return INBOUND_SCHEMA_NAME.test(name) && !EXCLUDED_SCHEMA_NAME.test(name);
}

function collectRequestPropertySchemas(objectNode: ESTree.ObjectExpression, inBody: boolean, out: Node[]): void {
  for (const property of objectNode.properties) {
    if (property.type !== "Property") continue;
    const key = getPropertyName(property);
    const value = unwrapExpression(property.value);
    if (value.type === "ObjectExpression") {
      collectRequestPropertySchemas(value, inBody || key === "body", out);
    } else if (REQUEST_PARTS.has(key ?? "") || (inBody && key === "schema")) {
      out.push(value);
    }
  }
}

function collectBoundaryParseSchemas(
  calls: readonly ESTree.CallExpression[],
  sourceCode: Readonly<SourceCode>,
  fileKind: BoundaryFileKind,
  out: Node[],
): void {
  const boundaryParams = collectBoundaryParamVars(sourceCode, fileKind);
  if (boundaryParams.size === 0) return;
  for (const call of calls) {
    if (isInCatchClause(call)) continue;
    const owner = enclosingFunction(call);
    if (owner === null) continue;
    const paramVars = boundaryParams.get(owner);
    if (paramVars === undefined || paramVars.size === 0) continue;
    const target = boundaryParseTarget(call, sourceCode);
    if (target === null) continue;
    const state: RequestDerivationState = {
      paramVars,
      sourceCode,
      seenVars: new Set(),
      awaited: false,
    };
    if (!isRequestDerived(target.input, state)) continue;
    out.push(target.schema);
  }
}

function boundaryParseTarget(
  call: ESTree.CallExpression,
  sourceCode: Readonly<SourceCode>,
): { readonly schema: Node; readonly input: Node } | null {
  const callee = unwrapExpression(call.callee);
  const standalone = zodFactory(callee, sourceCode);
  if (standalone !== null && ZOD_STANDALONE_PARSE_FUNCTIONS.has(standalone)) {
    const schema = nonSpreadArg(call, 0);
    const input = nonSpreadArg(call, 1);
    return schema !== null && input !== null ? { schema, input } : null;
  }
  const input = nonSpreadArg(call, 0);
  return callee.type === "MemberExpression" && input !== null ? { schema: callee.object, input } : null;
}

function collectBoundaryParamVars(
  sourceCode: Readonly<SourceCode>,
  fileKind: BoundaryFileKind,
): Map<BoundaryFunction, ReadonlySet<TsVariable>> {
  const result = new Map<BoundaryFunction, ReadonlySet<TsVariable>>();
  for (const entry of inputFunctionExports(sourceCode)) {
    const isRouteHandler = fileKind.isRouteFile && HTTP_HANDLER_NAMES.has(entry.key);
    const isServerAction = fileKind.isServerActionFile && entry.fn.async;
    if (!isRouteHandler && !isServerAction) continue;
    const paramVars = new Set<TsVariable>();
    for (const variable of sourceCode.getDeclaredVariables(entry.fn)) {
      const binding = tsVariable(variable);
      if (binding.defs.some((def) => def.type === "Parameter")) {
        paramVars.add(binding);
      }
    }
    if (paramVars.size > 0) result.set(entry.fn, paramVars);
  }
  return result;
}

function isInCatchClause(node: Node): boolean {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type === "CatchClause") return true;
    if (
      current.type === "ArrowFunctionExpression" ||
      current.type === "FunctionExpression" ||
      current.type === "FunctionDeclaration"
    ) {
      return false;
    }
  }
  return false;
}

function isRequestDerived(node: Node, state: RequestDerivationState): boolean {
  const current = unwrapExpression(node);
  switch (current.type) {
    case "Identifier":
      return isIdentifierRequestDerived(current, state);
    case "AwaitExpression":
      return isRequestDerived(current.argument, { ...state, awaited: true });
    case "ChainExpression":
      return isRequestDerived(current.expression, state);
    case "MemberExpression":
      return isRequestDerived(current.object, state);
    case "LogicalExpression":
      return isRequestDerived(current.left, state) || isRequestDerived(current.right, state);
    case "ConditionalExpression":
      return isRequestDerived(current.consequent, state) || isRequestDerived(current.alternate, state);
    case "ObjectExpression":
      return current.properties.some((prop) =>
        isRequestDerived(prop.type === "SpreadElement" ? prop.argument : prop.value, state),
      );
    case "ArrayExpression":
      return current.elements.some(
        (element) =>
          element !== null &&
          isRequestDerived(element.type === "SpreadElement" ? element.argument : element, state),
      );
    case "NewExpression":
      return isUrlConstructorRequestDerived(current, state);
    case "CallExpression":
      return isCallRequestDerived(current, state);
    default:
      return false;
  }
}

function isIdentifierRequestDerived(identifier: Identifier, state: RequestDerivationState): boolean {
  const variable = findVariable(state.sourceCode.getScope(identifier), identifier.name);
  if (variable === null) return false;
  if (state.paramVars.has(variable)) return true;
  if (state.seenVars.has(variable)) return false;
  state.seenVars.add(variable);
  for (const reference of variable.references) {
    if (reference.isWrite() && reference.writeExpr !== null && isRequestDerived(reference.writeExpr, state)) {
      return true;
    }
  }
  return false;
}

function isUrlConstructorRequestDerived(expr: ESTree.NewExpression, state: RequestDerivationState): boolean {
  const callee = unwrapExpression(expr.callee);
  if (callee.type !== "Identifier" || !URL_CONSTRUCTORS.has(callee.name)) return false;
  return anyArgRequestDerived(expr.arguments, { ...state, awaited: false });
}

function isCallRequestDerived(call: ESTree.CallExpression, state: RequestDerivationState): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "MemberExpression") {
    const method = getPropertyName(callee);
    if (method === null) return false;
    const receiver = unwrapExpression(callee.object);
    if (receiver.type === "Identifier" && receiver.name === "Object" && OBJECT_EXTRACT_METHODS.has(method)) {
      return anyArgRequestDerived(call.arguments, { ...state, awaited: false });
    }
    if (REQUEST_READ_METHODS.has(method)) {
      return isRequestDerived(callee.object, { ...state, awaited: false });
    }
    return false;
  }
  if (callee.type === "Identifier") {
    if (state.awaited || callee.name === "fetch") return false;
    return anyArgRequestDerived(call.arguments, { ...state, awaited: false });
  }
  return false;
}

function anyArgRequestDerived(
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  state: RequestDerivationState,
): boolean {
  return args.some((arg) => isRequestDerived(arg.type === "SpreadElement" ? arg.argument : arg, state));
}

function collectObjectShapes(
  node: Node,
  sourceCode: Readonly<SourceCode>,
  options: ShapeCollectOptions,
  visited: Set<Node>,
  out: ESTree.ObjectExpression[],
): void {
  const current = unwrapExpression(node);
  if (visited.has(current)) return;
  visited.add(current);
  if (current.type === "Identifier") {
    if (EXCLUDED_SCHEMA_NAME.test(current.name)) return;
    const resolved = stableConstInitializer(sourceCode, current);
    if (resolved !== null) collectObjectShapes(resolved.value, sourceCode, options, visited, out);
    return;
  }
  if (!options.allowLoose && isLooseChain(current, sourceCode)) return;
  collectChainShapes(current, sourceCode, options, visited, out);
}

function collectChainShapes(
  start: Node,
  sourceCode: Readonly<SourceCode>,
  options: ShapeCollectOptions,
  visited: Set<Node>,
  out: ESTree.ObjectExpression[],
): void {
  let current = start;
  while (current.type === "CallExpression" && !current.optional) {
    const factory = zodFactory(current.callee, sourceCode);
    if (factory !== null) {
      collectFactoryShapes(current, factory, sourceCode, options, visited, out);
      return;
    }
    const step = schemaMemberStep(current);
    if (step === null || (!options.allowLoose && LOOSE_OBJECT_METHODS.has(step.method))) return;
    if (EXTENSION_METHODS.has(step.method) || step.method === "merge") {
      collectExtendOrMergeArg(current, sourceCode, options, visited, out);
    }
    current = step.object;
    if (current.type === "Identifier") {
      collectObjectShapes(current, sourceCode, options, visited, out);
      return;
    }
  }
}

function isLooseChain(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  let current = unwrapExpression(node);
  while (current.type === "CallExpression" && !current.optional) {
    const factory = zodFactory(current.callee, sourceCode);
    if (factory !== null) return factory === "looseObject";
    const step = schemaMemberStep(current);
    if (step === null) return false;
    if (LOOSE_OBJECT_METHODS.has(step.method)) return true;
    current = step.object;
  }
  return false;
}

function collectFactoryShapes(
  call: ESTree.CallExpression,
  factory: string,
  sourceCode: Readonly<SourceCode>,
  options: ShapeCollectOptions,
  visited: Set<Node>,
  out: ESTree.ObjectExpression[],
): void {
  if (STRICT_OBJECT_FACTORIES.has(factory) || (options.allowLoose && factory === "looseObject")) {
    const shape = objectShapeArg(call);
    if (shape !== null) out.push(shape);
    return;
  }
  if (options.allowUnions && (factory === "discriminatedUnion" || factory === "union" || factory === "xor")) {
    collectUnionBranchShapes(call, factory === "discriminatedUnion" ? 1 : 0, sourceCode, options, visited, out);
    return;
  }
  if (WRAPPER_FACTORIES.has(factory)) {
    const innerArg = nonSpreadArg(call, 0);
    if (innerArg !== null) collectObjectShapes(innerArg, sourceCode, options, visited, out);
  }
}

function collectUnionBranchShapes(
  call: ESTree.CallExpression,
  optionsIndex: number,
  sourceCode: Readonly<SourceCode>,
  options: ShapeCollectOptions,
  visited: Set<Node>,
  out: ESTree.ObjectExpression[],
): void {
  const optionsArg = nonSpreadArg(call, optionsIndex);
  if (optionsArg?.type !== "ArrayExpression") return;
  for (const element of optionsArg.elements) {
    if (element !== null && element.type !== "SpreadElement") {
      collectObjectShapes(element, sourceCode, options, visited, out);
    }
  }
}

function collectExtendOrMergeArg(
  call: ESTree.CallExpression,
  sourceCode: Readonly<SourceCode>,
  options: ShapeCollectOptions,
  visited: Set<Node>,
  out: ESTree.ObjectExpression[],
): void {
  const arg = nonSpreadArg(call, 0);
  if (arg === null) return;
  if (arg.type === "ObjectExpression") {
    out.push(arg);
  } else {
    collectObjectShapes(arg, sourceCode, options, visited, out);
  }
}

function inspectObjectShape(
  shape: ESTree.ObjectExpression,
  sourceCode: Readonly<SourceCode>,
  inspectedShapes: Set<ESTree.ObjectExpression>,
  report: BoundReporter,
): void {
  if (inspectedShapes.has(shape)) return;
  inspectedShapes.add(shape);
  for (const { property } of zodObjectFields(shape)) {
    const fieldName = getPropertyName(property) ?? "field";
    checkFieldValue(property.value, property, fieldName, sourceCode, inspectedShapes, report);
  }
}

function checkFieldValue(
  valueNode: Node,
  reportTarget: Node,
  fieldName: string,
  sourceCode: Readonly<SourceCode>,
  inspectedShapes: Set<ESTree.ObjectExpression>,
  report: BoundReporter,
): void {
  const inlineShapes = collectInlineObjectShapes(valueNode, sourceCode);
  if (inlineShapes.length > 0) {
    for (const shape of inlineShapes) {
      inspectObjectShape(shape, sourceCode, inspectedShapes, report);
    }
    const inlineChain = zodSchemaChain(valueNode, sourceCode);
    if (inlineChain !== null) {
      checkArraySegments(inlineChain.methods, false, reportTarget, fieldName, sourceCode, report);
    }
    return;
  }
  const wrapper = unwrapWrapperFactory(valueNode, sourceCode);
  if (wrapper !== null) {
    if (!wrapper.bounded && wrapper.inner !== null) {
      checkFieldValue(wrapper.inner, reportTarget, fieldName, sourceCode, inspectedShapes, report);
    }
    return;
  }
  const chain = fieldSchemaChain(valueNode, sourceCode);
  if (chain === null) return;
  if (STRING_FACTORIES.has(chain.factory)) {
    checkStringChain(chain.methods, reportTarget, fieldName, sourceCode, report);
    return;
  }
  if (chain.factory === "array") {
    checkArraySegments(chain.methods, true, reportTarget, fieldName, sourceCode, report);
    const elementArg = nonSpreadArg(chain.base, 0);
    if (elementArg !== null) {
      checkFieldValue(elementArg, reportTarget, fieldName, sourceCode, inspectedShapes, report);
    }
    return;
  }
  checkArraySegments(chain.methods, false, reportTarget, fieldName, sourceCode, report);
}

/** The schema chain of a field, followed through `const` schemas declared earlier in the same file. */
function fieldSchemaChain(node: Node, sourceCode: Readonly<SourceCode>): ZodSchemaChain | null {
  const direct = zodSchemaChain(node, sourceCode);
  if (direct !== null) return direct;
  const current = unwrapExpression(node);
  if (current.type === "Identifier") {
    const resolved = stableConstInitializer(sourceCode, current);
    return resolved === null ? null : fieldSchemaChain(resolved.value, sourceCode);
  }
  if (current.type !== "CallExpression" || current.optional) return null;
  const step = schemaMemberStep(current);
  if (step === null) return null;
  const base = fieldSchemaChain(step.object, sourceCode);
  return base === null ? null : { ...base, methods: [...base.methods, { name: step.method, call: current }] };
}

function collectInlineObjectShapes(node: Node, sourceCode: Readonly<SourceCode>): ESTree.ObjectExpression[] {
  const shapes: ESTree.ObjectExpression[] = [];
  let current = unwrapExpression(node);
  while (current.type === "CallExpression" && !current.optional) {
    const factory = zodFactory(current.callee, sourceCode);
    if (factory !== null) {
      const shape = STRICT_OBJECT_FACTORIES.has(factory) || factory === "looseObject" ? objectShapeArg(current) : null;
      if (shape !== null) shapes.push(shape);
      break;
    }
    const step = schemaMemberStep(current);
    if (step === null) break;
    if (EXTENSION_METHODS.has(step.method)) {
      const shape = objectShapeArg(current);
      if (shape !== null) shapes.push(shape);
    }
    current = step.object;
  }
  return shapes;
}

function unwrapWrapperFactory(
  node: Node,
  sourceCode: Readonly<SourceCode>,
): { readonly bounded: boolean; readonly inner: Node | null } | null {
  let current = unwrapExpression(node);
  let bounded = false;
  while (current.type === "CallExpression" && !current.optional) {
    const factory = zodFactory(current.callee, sourceCode);
    if (factory !== null) {
      return WRAPPER_FACTORIES.has(factory) ? { bounded, inner: nonSpreadArg(current, 0) } : null;
    }
    const step = schemaMemberStep(current);
    if (step === null) return null;
    if (WRAPPER_BOUNDING_METHODS.has(step.method)) bounded = true;
    current = step.object;
  }
  return null;
}

function schemaMemberStep(call: ESTree.CallExpression): { readonly method: string; readonly object: Node } | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  if (method === null || NON_SCHEMA_METHODS.has(method)) return null;
  return { method, object: unwrapExpression(callee.object) };
}

function objectShapeArg(call: ESTree.CallExpression): ESTree.ObjectExpression | null {
  const arg = nonSpreadArg(call, 0);
  return arg?.type === "ObjectExpression" ? arg : null;
}

function nonSpreadArg(call: ESTree.CallExpression, index: number): Node | null {
  const arg = call.arguments[index];
  if (arg === undefined || arg.type === "SpreadElement") return null;
  return unwrapExpression(arg);
}

function checkStringChain(
  methods: readonly ZodMethod[],
  reportTarget: Node,
  fieldName: string,
  sourceCode: Readonly<SourceCode>,
  report: BoundReporter,
): void {
  const firstArrayIndex = methods.findIndex((method) => method.name === "array");
  const stringSegment = firstArrayIndex === -1 ? methods : methods.slice(0, firstArrayIndex);
  if (!hasBoundedMethod(stringSegment, BOUNDED_STRING_METHODS, sourceCode)) {
    report(reportTarget, "unboundedString", fieldName);
  }
  if (firstArrayIndex !== -1) {
    checkArraySegments(methods.slice(firstArrayIndex + 1), true, reportTarget, fieldName, sourceCode, report);
  }
}

function checkArraySegments(
  methods: readonly ZodMethod[],
  startsInArray: boolean,
  reportTarget: Node,
  fieldName: string,
  sourceCode: Readonly<SourceCode>,
  report: BoundReporter,
): void {
  let segmentStart = 0;
  let inArray = startsInArray;
  for (let index = 0; index < methods.length; index++) {
    if (methods[index]?.name !== "array") continue;
    if (inArray && !hasBoundedMethod(methods.slice(segmentStart, index), BOUNDED_ARRAY_METHODS, sourceCode)) {
      report(reportTarget, "unboundedArray", fieldName);
    }
    inArray = true;
    segmentStart = index + 1;
  }
  if (inArray && !hasBoundedMethod(methods.slice(segmentStart), BOUNDED_ARRAY_METHODS, sourceCode)) {
    report(reportTarget, "unboundedArray", fieldName);
  }
}

function hasBoundedMethod(
  methods: readonly ZodMethod[],
  allowed: ReadonlySet<string>,
  sourceCode: Readonly<SourceCode>,
): boolean {
  return methods.some(
    (method) =>
      allowed.has(method.name) ||
      (method.name === "check" && hasCheckLengthBound(method.call, sourceCode)),
  );
}

function hasCheckLengthBound(call: ESTree.CallExpression, sourceCode: Readonly<SourceCode>): boolean {
  return call.arguments.some((argument) => {
    if (argument.type === "SpreadElement") return false;
    const unwrapped = unwrapExpression(argument);
    if (unwrapped.type !== "CallExpression" || unwrapped.optional) return false;
    const factory = zodFactory(unwrapped.callee, sourceCode);
    return factory !== null && CHECK_BOUND_FACTORIES.has(factory);
  });
}
