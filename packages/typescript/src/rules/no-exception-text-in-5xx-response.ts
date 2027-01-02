/**
 * @fileoverview no-exception-text-in-5xx-response — keep caught exception details out of public server errors.
 *
 * Port of the 18.x `no-exception-text-in-5xx-response` rule. The rule is untyped, so the port
 * covers all of it. `ASTUtils.getStaticValue(node, scope)` is ported in
 * `_get-static-value.ts`.
 */

import { defineRule, type ESTree, type Node, type TsVariable } from "../types.js";
import { tsReference } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { nativeRuntimeUnchanged } from "../utils/native-runtime-unchanged.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticPropertyName } from "../utils/static-string.js";
import { EQUALITY_OPERATORS } from "../utils/syntax-kinds.js";
import { serverActionErrorResults } from "./_server-action-error-results.js";
import { getStaticValue } from "./_get-static-value.js";
import { isHonoContext, isHonoThrownError } from "./_http-hono-bindings.js";

const NAME = "no-exception-text-in-5xx-response";
const HONO_RESPONSE_METHODS: ReadonlySet<string> = new Set(["body", "json", "text"]);
/** String methods that return a part of the same text. */
const PARTIAL_TEXT_METHODS: ReadonlySet<string | null> = new Set(["slice", "substring", "trim"]);
/** Methods that look their argument up in a list, set or pattern. */
const LOOKUP_METHODS: ReadonlySet<string | null> = new Set(["has", "includes", "test"]);

type Variable = TsVariable;
type Identifier = Node & { readonly type: "Identifier"; readonly name: string };

type Definition = Variable["defs"][number];

function nextResponseLocals(program: ESTree.Program): readonly string[] {
  return program.body.flatMap((statement) =>
    statement.type === "ImportDeclaration" && statement.source.value === "next/server"
      ? statement.specifiers.flatMap((specifier) =>
        specifier.type === "ImportSpecifier" && specifier.imported.type === "Identifier" &&
          specifier.imported.name === "NextResponse" ? [specifier.local.name] : [])
      : []);
}

function isNextResponseImport(definition: Definition): boolean {
  const specifier = definition.node;
  const statement = definition.parent;
  return definition.type === "ImportBinding" && specifier.type === "ImportSpecifier" &&
    specifier.imported.type === "Identifier" && specifier.imported.name === "NextResponse" &&
    statement?.type === "ImportDeclaration" && statement.source.value === "next/server";
}

/** A `typeof x` or `typeof x.y` query names the binding without using its value. */
function insideTypeQuery(node: Node): boolean {
  let typeName: Node = node;
  for (let up = parentOf(typeName); up?.type === "TSQualifiedName"; up = parentOf(typeName)) typeName = up;
  return parentOf(typeName)?.type === "TSTypeQuery";
}

/** Uses that read the binding without letting the object escape. */
function inertUse(parent: Node, value: Node): boolean {
  return (parent.type === "CatchClause" && parent.param === value) ||
    parent.type === "ImportSpecifier" ||
    (parent.type === "NewExpression" && parent.callee === value) ||
    (parent.type === "MemberExpression" && parent.object === value) ||
    (parent.type === "BinaryExpression" && parent.operator === "instanceof" && parent.left === value) ||
    (parent.type === "UnaryExpression" && parent.operator === "typeof");
}

function isComparedWithKnownText(name: Node): boolean {
  // A text that is compared with or looked up among known ones may be a public one.
  const value = outerExpression(name);
  const parent = parentOf(value);
  if (parent?.type === "SwitchStatement") return parent.discriminant === value;
  if (parent?.type === "BinaryExpression") return EQUALITY_OPERATORS.has(parent.operator);
  if (parent?.type !== "CallExpression" || parent.callee === value) return false;
  const callee = unwrapExpression(parent.callee);
  return callee.type === "MemberExpression" && LOOKUP_METHODS.has(getPropertyName(callee));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Keep caught exception messages and stacks out of returned 5xx responses and Server Action results.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      exceptionText: "Caught exception text enters a returned 5xx response. Return a generic public message and retain details in server-side logs.",
      serverActionExceptionText: "Caught exception text enters an exported Server Action result. Return a stable public error and retain details in server-side diagnostics.",
    },
  },
  createOnce(context) {
    let candidates: { readonly node: ESTree.CallExpression | ESTree.NewExpression; readonly errors: readonly Variable[] }[] = [];
    let changedErrors = new Set<Variable>();
    let aliasOrigin = new Map<Variable, Variable>();
    let stableBindings = new WeakMap<Variable, boolean>();
    let constantErrors = new Map<Variable, readonly Variable[]>();
    let referenceIdentifiers: WeakSet<Node> | undefined;
    let uncertainSerialization = false;
    // Only catch parameters and response factories can matter, so cheap name checks skip scope lookups.
    let catchNames = new Set<string>();
    let responseNames = new Set<string>();
    let hasHonoImport = false;

    function valueReference(node: Identifier): boolean {
      referenceIdentifiers ??= new WeakSet(context.sourceCode.scopeManager?.scopes.flatMap((scope) => scope.references
        .filter((reference) => tsReference(reference).isValueReference !== false)
        .map((reference) => reference.identifier as Node)) ?? []);
      return referenceIdentifiers.has(node);
    }

    function binding(identifier: Identifier): Variable | null {
      return findVariable(context.sourceCode.getScope(identifier), identifier.name);
    }

    function stable(variable: Variable): boolean {
      const cached = stableBindings.get(variable);
      if (cached !== undefined) return cached;
      const result = !variable.references.some((reference) => reference.isWrite() && reference.init !== true);
      stableBindings.set(variable, result);
      return result;
    }

    function ambientGlobal(node: Node): boolean {
      const value = unwrapExpression(node);
      if (value.type !== "Identifier" || value.name !== "globalThis") return false;
      const variable = binding(value);
      return variable === null || variable.defs.length === 0;
    }

    function caughtValue(node: Node): Variable | null {
      const value = unwrapExpression(node);
      if (value.type !== "Identifier" || !catchNames.has(value.name)) return null;
      const variable = binding(value);
      const definition = variable?.defs.length === 1 ? variable.defs[0] : undefined;
      const clause = definition?.node;
      if (variable === null || !stable(variable)) return null;
      return definition?.type === "CatchClause" && clause?.type === "CatchClause" && clause.param?.type === "Identifier" ||
        aliasOrigin.has(variable) || hasHonoImport && isHonoThrownError(variable, context.sourceCode) ? variable : null;
    }

    function responseFactory(node: Node): boolean {
      const value = unwrapExpression(node);
      if (value.type !== "Identifier" || !responseNames.has(value.name)) return false;
      const variable = binding(value);
      if (variable === null) return value.name === "Response";
      const [definition] = variable.defs;
      if (definition === undefined) return value.name === "Response" && stable(variable);
      return variable.defs.length === 1 && isNextResponseImport(definition) && stable(variable);
    }

    function properties(node: Node): ReadonlyMap<string, Node> | null {
      const value = unwrapExpression(node);
      if (value.type !== "ObjectExpression") return null;
      const fields = new Map<string, Node>();
      for (const property of value.properties) {
        if (property.type !== "Property" || property.method || property.kind !== "init") return null;
        const name = staticPropertyName(property, context.sourceCode);
        if (name === null || name === "toJSON" || name === "__proto__") return null;
        fields.set(name, property.value);
      }
      return fields;
    }

    function serverErrorOptions(node: Node): boolean {
      const field = properties(node)?.get("status");
      return field !== undefined && serverErrorStatus(field);
    }

    function serverErrorStatus(node: Node): boolean {
      const status = unwrapExpression(node);
      return status.type === "Literal" && typeof status.value === "number" &&
        Number.isInteger(status.value) && status.value >= 500 && status.value <= 599;
    }

    function stringifiedError(call: ESTree.CallExpression): Variable | null {
      const callee = unwrapExpression(call.callee);
      const argument = call.arguments[0];
      if (callee.type !== "Identifier" || callee.name !== "String" || call.arguments.length !== 1 || argument === undefined) return null;
      const global = binding(callee);
      return global === null || global.defs.length === 0 && stable(global) ? caughtValue(argument) : null;
    }

    function payloadErrors(node: Node): readonly Variable[] {
      const value = unwrapExpression(node);
      switch (value.type) {
        case "ObjectExpression":
          return [...properties(value)?.values() ?? []].flatMap(payloadErrors);
        case "ArrayExpression":
          return arrayErrors(value);
        case "ConditionalExpression":
        case "LogicalExpression":
          return branchValues(value).flatMap(payloadErrors);
        default:
          return textErrors(value);
      }
    }

    function textErrors(node: Node): readonly Variable[] {
      // Only text: an object in a constant can change before the response is made.
      const value = unwrapExpression(node);
      switch (value.type) {
        case "ChainExpression":
          return textErrors(value.expression);
        case "Identifier":
          return constantTextErrors(value);
        case "MemberExpression":
          return exceptionTextErrors(value);
        case "TemplateLiteral":
          return value.expressions.flatMap(textErrors);
        case "CallExpression":
          return convertedTextErrors(value);
        case "ConditionalExpression":
        case "LogicalExpression":
          return branchValues(value).flatMap(textErrors);
        case "BinaryExpression":
          return value.operator === "+" ? [...textErrors(value.left), ...textErrors(value.right)] : [];
        default:
          return [];
      }
    }

    function constantTextErrors(name: Identifier): readonly Variable[] {
      const constant = stableConstInitializer(context.sourceCode, name);
      if (constant === null) return [];
      const { value, variable } = constant;
      const known = constantErrors.get(variable);
      if (known !== undefined) return known;
      const isChecked = variable.references.some((reference) => isComparedWithKnownText(reference.identifier));
      const errors = isChecked ? [] : [...new Set(textErrors(value))];
      constantErrors.set(variable, errors);
      return errors;
    }

    function convertedTextErrors(call: ESTree.CallExpression): readonly Variable[] {
      // `String(error)`, or a part of the text such as `error.message.trim()`.
      const callee = unwrapExpression(call.callee);
      if (callee.type === "MemberExpression") {
        return PARTIAL_TEXT_METHODS.has(staticPropertyName(callee, context.sourceCode)) ? textErrors(callee.object) : [];
      }
      const error = stringifiedError(call);
      return error === null ? [] : [error];
    }

    function exceptionTextErrors(member: ESTree.MemberExpression): readonly Variable[] {
      const name = staticPropertyName(member, context.sourceCode);
      const variable = name === "message" || name === "stack" ? caughtValue(member.object) : null;
      return variable === null ? [] : [variable];
    }

    function arrayErrors(array: ESTree.ArrayExpression): readonly Variable[] {
      return array.elements.some((element) => element?.type === "SpreadElement")
        ? [] : array.elements.flatMap((element) => element === null ? [] : payloadErrors(element));
    }

    function branchValues(value: ESTree.ConditionalExpression | ESTree.LogicalExpression): readonly Node[] {
      const sourceCode = context.sourceCode;
      if (value.type === "ConditionalExpression") {
        const test = getStaticValue(unwrapExpression(value.test), sourceCode.getScope(value.test));
        return test === null ? [value.consequent, value.alternate] : [test.value ? value.consequent : value.alternate];
      }
      const left = getStaticValue(unwrapExpression(value.left), sourceCode.getScope(value.left));
      if (left === null) return value.operator === "&&" ? [value.right] : [value.left, value.right];
      let useRight: boolean;
      switch (value.operator) {
        case "??": useRight = left.value == null; break;
        case "&&": useRight = Boolean(left.value); break;
        case "||": useRight = !left.value; break;
        default: void (value.operator satisfies never); useRight = false; break;
      }
      return useRight ? [value.right] : [];
    }

    function recordWrite(target: Node): void {
      const value = unwrapExpression(target);
      if (value.type === "ObjectPattern") {
        for (const property of value.properties) recordWrite(property.type === "RestElement" ? property.argument : property.value);
      } else if (value.type === "ArrayPattern") {
        for (const element of value.elements) if (element !== null) recordWrite(element);
      } else if (value.type === "AssignmentPattern") recordWrite(value.left);
      else if (value.type === "RestElement") recordWrite(value.argument);
      else if (value.type === "MemberExpression") recordMemberWrite(value);
    }

    function recordMemberWrite(member: ESTree.MemberExpression): void {
      const name = staticPropertyName(member, context.sourceCode);
      if (responseFactory(member.object) || name === "toJSON" ||
        (ambientGlobal(member.object) && (name === "Response" || member.computed))) {
        uncertainSerialization = true;
      }
      const error = caughtValue(member.object);
      if (error !== null) {
        changedErrors.add(error);
        const origin = aliasOrigin.get(error);
        if (origin !== undefined) changedErrors.add(origin);
      }
    }

    function printedToConsole(value: Node): boolean {
      // `console.error("failed", error)`, also inside `{ error }` or a conditional: the console only reads it.
      let child = value;
      for (let parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
        switch (parent.type) {
          case "ArrayExpression":
          case "ConditionalExpression":
          case "LogicalExpression":
          case "ObjectExpression":
          case "Property":
            break;
          case "CallExpression":
            return parent.callee !== child && isConsoleMethod(parent.callee);
          default:
            if (unwrapExpression(parent) !== unwrapExpression(child)) return false;
        }
      }
      return false;
    }

    function isConsoleMethod(callee: Node): boolean {
      const method = unwrapExpression(callee);
      const receiver = method.type === "MemberExpression" ? unwrapExpression(method.object) : null;
      return receiver?.type === "Identifier" && receiver.name === "console" && isUnshadowedGlobal(context.sourceCode, receiver) &&
        nativeRuntimeUnchanged(context.sourceCode, "console");
    }

    /** Passing a factory or caught object to another call loses local mutation proof. */
    function escapesToCall(argument: Node): boolean {
      const value = unwrapExpression(argument);
      return responseFactory(value) || ambientGlobal(value) ||
        (value.type === "MemberExpression" && staticPropertyName(value, context.sourceCode) === "prototype");
    }

    function recordResponse(node: ESTree.CallExpression | ESTree.NewExpression, payload: Node): void {
      if (!directlyReturned(node)) return;
      const errors = payloadErrors(payload);
      if (errors.length > 0) candidates.push({ node, errors });
    }

    function directlyReturned(node: Node): boolean {
      let current = node;
      for (let parent = parentOf(current); parent !== null &&
        (parent.type === "AwaitExpression" || parent.type === "ChainExpression" ||
          unwrapExpression(parent) === current); parent = parentOf(current)) {
        current = parent;
      }
      const parent = parentOf(current);
      return parent?.type === "ReturnStatement" ||
        (parent?.type === "ArrowFunctionExpression" && parent.body === current);
    }

    function recordHonoErrorParameter(handler: Node | undefined): void {
      if (handler?.type !== "ArrowFunctionExpression" && handler?.type !== "FunctionExpression") return;
      const parameter = handler.params[0];
      if (parameter?.type !== "Identifier") return;
      const variable = binding(parameter);
      if (variable !== null && isHonoThrownError(variable, context.sourceCode)) catchNames.add(parameter.name);
    }

    function honoContext(node: Node): boolean {
      if (!hasHonoImport) return false;
      const receiver = unwrapExpression(node);
      if (receiver.type !== "Identifier") return false;
      const variable = binding(receiver);
      return variable !== null && isHonoContext(variable, context.sourceCode);
    }

    return {
      before() {
        const sourceCode = context.sourceCode;
        const text = sourceCode.text;
        if ((!text.includes("catch") && !text.includes("onError")) ||
          isTestFile({ filename: context.filename, cwd: context.cwd }) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
        candidates = [];
        changedErrors = new Set();
        aliasOrigin = new Map();
        stableBindings = new WeakMap();
        constantErrors = new Map();
        referenceIdentifiers = undefined;
        uncertainSerialization = false;
        catchNames = new Set();
        responseNames = new Set(["Response", ...nextResponseLocals(sourceCode.ast)]);
        hasHonoImport = sourceCode.ast.body.some(statement => statement.type === "ImportDeclaration" &&
          /^(?:hono|@hono\/zod-openapi)(?:$|\/)/u.test(statement.source.value));
        return undefined;
      },
      CatchClause(node: ESTree.CatchClause): void {
        if (node.param?.type === "Identifier") catchNames.add(node.param.name);
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const declaration = parentOf(node);
        if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const" ||
          node.id.type !== "Identifier" || node.init === null) return;
        const origin = caughtValue(node.init);
        const alias = binding(node.id);
        if (origin === null || aliasOrigin.has(origin) || alias === null) return;
        catchNames.add(node.id.name);
        aliasOrigin.set(alias, origin);
      },
      Identifier(node: ESTree.IdentifierReference): void {
        if ((!catchNames.has(node.name) && !responseNames.has(node.name)) || !valueReference(node) || insideTypeQuery(node)) return;
        const error = caughtValue(node);
        if (error === null && !responseFactory(node)) return;
        const value = outerExpression(node);
        const parent = parentOf(value);
        if (parent === null || inertUse(parent, value) ||
          (error !== null && (parent.type === "CallExpression" && stringifiedError(parent) === error || printedToConsole(value))) ||
          (parent.type === "VariableDeclarator" && parent.id.type === "Identifier" &&
            ((parent.id === value && error !== null && aliasOrigin.has(error)) ||
              (parent.init === value && error !== null && aliasOrigin.get(binding(parent.id)!) === error)))) return;
        // Aliases, storage and unknown consumers can mutate or sanitize this object.
        if (error !== null) {
          changedErrors.add(error);
          const origin = aliasOrigin.get(error);
          if (origin !== undefined) changedErrors.add(origin);
        }
        else uncertainSerialization = true;
      },
      AssignmentExpression(node: ESTree.AssignmentExpression): void { recordWrite(node.left); },
      UpdateExpression(node: ESTree.UpdateExpression): void { recordWrite(node.argument); },
      UnaryExpression(node: ESTree.UnaryExpression): void { if (node.operator === "delete") recordWrite(node.argument); },
      ForInStatement(node: ESTree.ForInStatement): void { recordWrite(node.left); },
      ForOfStatement(node: ESTree.ForOfStatement): void { recordWrite(node.left); },
      CallExpression(node: ESTree.CallExpression): void {
        if (node.arguments.some(escapesToCall)) uncertainSerialization = true;
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const error = caughtValue(callee.object);
        if (error !== null) {
          changedErrors.add(error);
          const origin = aliasOrigin.get(error);
          if (origin !== undefined) changedErrors.add(origin);
        }
        const method = staticPropertyName(callee, context.sourceCode);
        if (method === "onError" && hasHonoImport) recordHonoErrorParameter(node.arguments[0]);
        if (method === null || !HONO_RESPONSE_METHODS.has(method)) return;
        const [payload, options] = node.arguments;
        if (payload === undefined || options === undefined) return;
        if (method === "json" && node.arguments.length === 2 && responseFactory(callee.object) && serverErrorOptions(options) ||
          node.arguments.length <= 3 && (serverErrorStatus(options) || serverErrorOptions(options)) && honoContext(callee.object)) {
          recordResponse(node, payload);
        }
      },
      NewExpression(node: ESTree.NewExpression): void {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier" || callee.name !== "Response" || !responseFactory(callee)) return;
        const [payload, options] = node.arguments;
        if (payload !== undefined && options !== undefined && node.arguments.length === 2 && serverErrorOptions(options)) {
          recordResponse(node, payload);
        }
      },
      "Program:exit"(): void {
        if (uncertainSerialization) return;
        for (const node of serverActionErrorResults(context.sourceCode)) context.report({ node, messageId: "serverActionExceptionText" });
        for (const candidate of candidates) {
          if (candidate.errors.some((error) => !changedErrors.has(error) && !changedErrors.has(aliasOrigin.get(error)!))) {
            context.report({ node: candidate.node, messageId: "exceptionText" });
          }
        }
      },
    };
  },
});
