/**
 * @fileoverview require-constrained-schema-integer — declare the domain of numeric Zod fields.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isZodModule, SCHEMA_INTEGER_FIELD_MINIMUMS } from "../utils/zod.js";

type IdentifierNode = Extract<Node, { type: "Identifier" }>;

const NAME = "require-constrained-schema-integer";
const MAX_PORT = 65_535;
const MAX_PERCENTAGE = 100;

const NUMBER_FACTORIES: ReadonlySet<string> = new Set(["number", "coerce.number", "int", "int32", "uint32", "float32", "float64"]);
const INTEGER_FACTORIES: ReadonlySet<string> = new Set(["int", "int32", "uint32"]);
const OBJECT_FACTORIES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject"]);
const LOWER_BOUNDS: ReadonlySet<string> = new Set(["min", "gte", "gt"]);
const UPPER_BOUNDS: ReadonlySet<string> = new Set(["max", "lte", "lt"]);
const PRESERVING: ReadonlySet<string> = new Set([
  "optional", "nullable", "nullish", "default", "catch", "readonly", "brand", "describe", "meta",
  "finite", "safe", "multipleOf", "prefault",
]);
const DOMAIN_CHECKS: ReadonlySet<string> = new Set([
  "int", "min", "gte", "gt", "max", "lte", "lt", "positive", "nonnegative", "negative",
  "nonpositive", "finite", "safe", "multipleOf", "step",
]);
const WRAPPERS: ReadonlySet<string> = new Set([...PRESERVING, ...UPPER_BOUNDS, ...LOWER_BOUNDS]);

const SIGNED_ROLE =
  /(?:^|[_-]|(?<=[a-z])(?=[A-Z]))(?:[Dd]elta|[Dd]iff|[Cc]hange|[Aa]djustment|[Tt]rend|[Gg]rowth|[Vv]ariance|[Gg]ain|[Ll]oss|[Mm]argin)(?:$|[_-]|(?=[A-Z]))/u;
const NONNEG_INT_SUFFIX = /(?:Count|Attempts|Retries)$|_(?:count|attempts|retries)$/u;
const POSITIVE_INT_SUFFIX = /(?:PageSize)$|_page_size$/u;
const PORT_FIELD = /^(?:port)$|(?:[a-z0-9]Port|_port)$/u;
const EXEMPT_PORT_FIELD = /view_?port$/iu;
const PERCENTAGE_FIELD = /^(?:percentage|percent)$|(?:Percentage|Percent|_percentage|_percent)$/u;
const DURATION_FIELD =
  /^(?:timeoutMs|timeout_ms|durationMs|duration_ms|durationSeconds|duration_seconds|delayMs|delay_ms)$|(?:TimeoutMs|DurationMs|DurationSeconds|DelayMs|_timeout_ms|_duration_ms|_duration_seconds|_delay_ms)$/u;

type ImportClause = ESTree.ImportSpecifier | ESTree.ImportNamespaceSpecifier | ESTree.ImportDefaultSpecifier;
interface ChainCall {
  readonly method: string;
  readonly call: ESTree.CallExpression;
}

interface FieldPolicy {
  readonly requireInt: boolean;
  readonly minimum: number;
  readonly maximum: number | undefined;
  readonly messageId: "constrainInteger" | "constrainPort" | "constrainPercentage" | "constrainNonNegative";
}

function resolveFieldPolicy(field: string): FieldPolicy | null {
  if (SIGNED_ROLE.test(field)) return null;
  if (PORT_FIELD.test(field) && !EXEMPT_PORT_FIELD.test(field)) {
    return { requireInt: true, minimum: 0, maximum: MAX_PORT, messageId: "constrainPort" };
  }
  const exactMinimum = SCHEMA_INTEGER_FIELD_MINIMUMS.get(field);
  if (exactMinimum !== undefined) {
    return { requireInt: true, minimum: exactMinimum, maximum: undefined, messageId: "constrainInteger" };
  }
  if (POSITIVE_INT_SUFFIX.test(field)) {
    return { requireInt: true, minimum: 1, maximum: undefined, messageId: "constrainInteger" };
  }
  if (NONNEG_INT_SUFFIX.test(field)) {
    return { requireInt: true, minimum: 0, maximum: undefined, messageId: "constrainInteger" };
  }
  if (PERCENTAGE_FIELD.test(field)) {
    return { requireInt: false, minimum: 0, maximum: MAX_PERCENTAGE, messageId: "constrainPercentage" };
  }
  if (DURATION_FIELD.test(field)) {
    return { requireInt: false, minimum: 0, maximum: undefined, messageId: "constrainNonNegative" };
  }
  return null;
}

function chainContract(name: string, calls: readonly ChainCall[], policy: FieldPolicy): boolean | null {
  if (!NUMBER_FACTORIES.has(name)) return null;
  const integer = INTEGER_FACTORIES.has(name) || calls.some(({ method }) => method === "int");
  let lowerOk = name === "uint32" && policy.minimum === 0;
  let upperOk = policy.maximum === undefined;
  for (const entry of calls) {
    const status = applyChainCall(entry, policy, integer);
    if (status === null) return null;
    lowerOk ||= status.lowerOk;
    upperOk ||= status.upperOk;
  }
  return (!policy.requireInt || integer) && lowerOk && upperOk;
}

function applyChainCall(
  { method, call }: ChainCall,
  policy: FieldPolicy,
  integer: boolean,
): { readonly lowerOk: boolean; readonly upperOk: boolean } | null {
  switch (method) {
    case "int": return { lowerOk: false, upperOk: false };
    case "positive": return { lowerOk: true, upperOk: false };
    case "nonnegative": return { lowerOk: policy.minimum === 0, upperOk: false };
    default: break;
  }
  if (LOWER_BOUNDS.has(method)) {
    const bound = lowerBound(call, policy.minimum, method === "gt" && integer);
    return bound === null ? null : { lowerOk: bound, upperOk: false };
  }
  if (UPPER_BOUNDS.has(method)) {
    if (policy.maximum === undefined) return { lowerOk: false, upperOk: false };
    const bound = upperBound(call, policy.maximum, method === "lt");
    return bound === null ? null : { lowerOk: false, upperOk: bound };
  }
  return PRESERVING.has(method) ? { lowerOk: false, upperOk: false } : null;
}

function explicitDomain(name: string, calls: readonly ChainCall[]): boolean | null {
  if (name !== "coerce.number" || calls.some(({ method }) => !DOMAIN_CHECKS.has(method) && !WRAPPERS.has(method))) {
    return null;
  }
  return calls.some(({ method }) => DOMAIN_CHECKS.has(method));
}

function lowerBound(call: ESTree.CallExpression, minimum: number, exclusiveInteger: boolean): boolean | null {
  const argument = call.arguments[0];
  if (argument === undefined || argument.type === "SpreadElement") return null;
  const bound = numericLiteral(argument);
  return bound === null || bound >= minimum - (exclusiveInteger ? 1 : 0);
}

function upperBound(call: ESTree.CallExpression, maximum: number, exclusive: boolean): boolean | null {
  const argument = call.arguments[0];
  if (argument === undefined || argument.type === "SpreadElement") return null;
  const bound = numericLiteral(argument);
  return bound === null || bound <= maximum + (exclusive ? 1 : 0);
}

function numericLiteral(node: Node): number | null {
  node = unwrapExpression(node);
  if (node.type === "Literal" && typeof node.value === "number") return node.value;
  if (node.type === "UnaryExpression" && (node.operator === "-" || node.operator === "+")) {
    const value = numericLiteral(node.argument);
    return value === null ? null : node.operator === "-" ? -value : value;
  }
  return null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Declare a numeric domain on Zod object fields.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      constrainInteger: "Declare `{{field}}` as an integer with a lower bound of {{minimum}} or greater, or reuse its named domain schema.",
      constrainPort: "Declare port field `{{field}}` as an integer bounded between 0 and 65535, or reuse a named port schema.",
      constrainPercentage: "Declare percentage field `{{field}}` with bounds between 0 and 100, or reuse a named percentage schema.",
      constrainNonNegative: "Declare duration/timeout field `{{field}}` as non-negative (`.nonnegative()` or `.min(0)`), or reuse a named duration schema.",
      numericDomain: "Declare the valid numeric domain for `{{field}}` on its Zod schema, or reuse a named domain schema.",
    },
  },
  createOnce(context) {
    function factory(node: Node): string | null {
      node = unwrapExpression(node);
      if (node.type === "Identifier") {
        const definition = imported(node);
        return definition?.type === "ImportSpecifier" ? importSpecifierName(definition) : null;
      }
      if (node.type !== "MemberExpression") return null;
      const method = getPropertyName(node);
      let receiver = unwrapExpression(node.object);
      let coerce = false;
      if (receiver.type === "MemberExpression" && getPropertyName(receiver) === "coerce") {
        coerce = true;
        receiver = unwrapExpression(receiver.object);
      }
      if (receiver.type !== "Identifier") return null;
      const definition = imported(receiver);
      if (definition === null) return null;
      const namespace = definition.type === "ImportSpecifier" ? importSpecifierName(definition) : "z";
      if (coerce ? namespace === "z" : namespace === "coerce") return method === "number" ? "coerce.number" : null;
      return !coerce && namespace === "z" ? method : null;
    }

    function imported(identifier: IdentifierNode): ImportClause | null {
      const variable = findVariable(context.sourceCode.getScope(identifier), identifier.name);
      const definition = variable?.defs[0]?.node;
      if (
        variable?.defs.length !== 1 ||
        (definition?.type !== "ImportSpecifier" &&
          definition?.type !== "ImportNamespaceSpecifier" &&
          definition?.type !== "ImportDefaultSpecifier")
      ) {
        return null;
      }
      const declaration = parentOf(definition);
      if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type" || !isZodModule(declaration.source.value)) {
        return null;
      }
      return definition.type === "ImportSpecifier" && definition.importKind === "type" ? null : definition;
    }

    function constrained(value: Node, policy: FieldPolicy | null): boolean | null {
      const calls: ChainCall[] = [];
      value = unwrapExpression(value);
      while (value.type === "CallExpression") {
        const name = factory(value.callee);
        if (name !== null) return policy === null ? explicitDomain(name, calls) : chainContract(name, calls, policy);
        const callee = unwrapExpression(value.callee);
        if (callee.type !== "MemberExpression") return null;
        const method = getPropertyName(callee);
        if (method === null) return null;
        calls.push({ method, call: value });
        value = unwrapExpression(callee.object);
      }
      return null;
    }

    return {
      before() {
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const [shape] = node.arguments;
        if (node.arguments.length !== 1 || shape?.type !== "ObjectExpression") return;
        const name = factory(node.callee);
        if (name === null || !OBJECT_FACTORIES.has(name)) return;
        for (const property of shape.properties) {
          if (property.type !== "Property" || property.computed || property.kind !== "init" || property.method) continue;
          const field = getPropertyName(property);
          if (field === null) continue;
          const policy = resolveFieldPolicy(field);
          if (constrained(property.value, policy) !== false) continue;
          if (policy === null) {
            context.report({ node: property, messageId: "numericDomain", data: { field } });
          } else {
            context.report({
              node: property,
              messageId: policy.messageId,
              data: { field, minimum: String(policy.minimum) },
            });
          }
        }
      },
    };
  },
});
