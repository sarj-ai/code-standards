/** @fileoverview _refused-answer — find a `safeParse` of another system's answer whose `error` nobody reads. */

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { contains, isFunction, isNullish, outerExpression, parentOf, unwrapChain } from "../utils/ast.js";
import { findVariable, getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";
import { booleanPolarity, followsFailedParse, followsFalseCondition } from "./_successful-parse-read.js";
import { safeParseInput } from "./_zod-schema.js";

const INCOMING_NAME = /req(?:uest)?$/iu;
/** Reads of the result that don't show why the schema refused. */
const SILENT_READS: ReadonlySet<string | null> = new Set(["data", "success"]);
const MAX_LOCALS = 2;
const HTTP_OK_MIN = 200;
const HTTP_REDIRECT = 300;
const HTTP_ERROR = 400;

interface RefusedAnswer {
  readonly name: string;
  /** The block whose statements see the result. */
  readonly block: Node;
  /** Whether a throw here stands for the refusal and leaves the function. */
  isLostAt(thrown: ESTree.ThrowStatement): boolean;
}

export function refusedAnswer({ id, init, parent }: ESTree.VariableDeclarator, source: SourceCode): RefusedAnswer | null {
  if (id.type !== "Identifier" || init === null) return null;
  const value = unwrapChain(init);
  const call = value.type === "AwaitExpression" ? unwrapChain(value.argument) : value;
  const input = call.type === "CallExpression" ? safeParseInput(call, source) : null;
  const block = parentOf(parent);
  const responses = new Set<TsVariable>();
  if (call.type !== "CallExpression" || input === null || block === null || !isAnswer(input, source, MAX_LOCALS, responses)) return null;
  const variable = findVariable(source.getScope(id), id.name);
  const isSilent = variable?.references.every((reference) =>
    reference.init === true || reference.isValueReference === false || isSilentRead(reference.identifier));
  if (isSilent !== true) return null;
  const origin = (node: Node) =>
    node.type === "Identifier" && findVariable(source.getScope(node), node.name) === variable ? call : null;
  const okPolarity = (test: Node) => responseOkPolarity(test, responses, source);
  return {
    name: id.name,
    block,
    isLostAt: (thrown) =>
      followsFailedParse(thrown, call, origin) && !isHandledHere(thrown) &&
      (responses.size === 0 || !followsFalseCondition(thrown, okPolarity) && !inFailedStatusSwitch(thrown, responses, source)),
  };
}

function isSilentRead(read: Node): boolean {
  const parent = parentOf(outerExpression(read));
  return parent?.type === "TSTypeQuery" || parent?.type === "TSQualifiedName" ||
    parent?.type === "MemberExpression" && SILENT_READS.has(getPropertyName(parent));
}

function isAnswer(node: Node, source: SourceCode, locals: number, responses: Set<TsVariable>): boolean {
  const value = unwrapChain(node);
  switch (value.type) {
    case "AwaitExpression":
      return isAnswer(value.argument, source, locals, responses);
    case "CallExpression": {
      const callee = unwrapChain(value.callee);
      if (callee.type !== "MemberExpression") return false;
      const method = getPropertyName(callee);
      if (method === "catch") return isAnswer(callee.object, source, locals, responses);
      if (method !== "json" || value.arguments.length !== 0 || !isFetched(callee.object, source)) return false;
      const response = variableOf(callee.object, source);
      if (response !== null) responses.add(response);
      return true;
    }
    case "Identifier":
      return locals > 0 && everyValue(writtenValues(value, source), (written) =>
        !isWrittenOnCondition(written, value) && isAnswer(written, source, locals - 1, responses));
    default:
      return false;
  }
}

function isWrittenOnCondition(written: Node, use: Node): boolean {
  for (let node = parentOf(written); node !== null && !contains(node, use); node = parentOf(node)) {
    if (node.type === "IfStatement" || node.type === "SwitchStatement") return true;
  }
  return false;
}

function isFetched(node: Node, source: SourceCode): boolean {
  const value = unwrapChain(node);
  if (value.type === "AwaitExpression") return unwrapChain(value.argument).type === "CallExpression";
  if (value.type !== "Identifier" || INCOMING_NAME.test(value.name)) return false;
  return isResponseParameter(value, source) || everyValue(writtenValues(value, source), (written) =>
    unwrapChain(written).type === "AwaitExpression" && isFetched(written, source));
}

function isResponseParameter(identifier: Identifier, source: SourceCode): boolean {
  const definition = findVariable(source.getScope(identifier), identifier.name)?.defs[0];
  const type = definition?.type === "Parameter" && definition.name.type === "Identifier"
    ? definition.name.typeAnnotation?.typeAnnotation : undefined;
  return type?.type === "TSTypeReference" && type.typeName.type === "Identifier" &&
    type.typeName.name === "Response" && isUnshadowedGlobal(source, type.typeName);
}

function writtenValues(identifier: Identifier, source: SourceCode): readonly Node[] {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable?.defs[0]?.type !== "Variable" ? []
    : variable.references.flatMap(({ writeExpr }) => writeExpr == null ? [] : [writeExpr as Node]);
}

function everyValue(values: readonly Node[], matches: (value: Node) => boolean): boolean {
  const present = values.filter((value) => !isNullish(value));
  return present.length > 0 && present.every(matches);
}

function isHandledHere(thrown: Node): boolean {
  for (let node = thrown, parent = parentOf(node); parent !== null && !isFunction(parent); node = parent, parent = parentOf(node)) {
    if (parent.type === "CatchClause" || parent.type === "TryStatement" && parent.block === node && parent.handler !== null) return true;
  }
  return false;
}

function responseOkPolarity(node: Node, responses: ReadonlySet<TsVariable>, source: SourceCode): boolean | null {
  const expr = unwrapChain(node);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    const inner = responseOkPolarity(expr.argument, responses, source);
    return inner === null ? null : !inner;
  }
  if (expr.type === "LogicalExpression") return logicalOkPolarity(expr, responses, source);
  return booleanPolarity(expr, (leaf) => responseOkLeaf(leaf, responses, source));
}

function logicalOkPolarity(
  expr: ESTree.LogicalExpression,
  responses: ReadonlySet<TsVariable>,
  source: SourceCode,
): boolean | null {
  const left = responseOkPolarity(expr.left, responses, source);
  const right = responseOkPolarity(expr.right, responses, source);
  switch (expr.operator) {
    case "&&":
      if (left === false || right === false) return false;
      return left === true && right === true || isOkStatusRange(expr.left, expr.right, responses, source) ? true : null;
    case "||":
      return left === false && right === false ? false : null;
    case "??":
      return null;
  }
}

function isOkStatusRange(left: Node, right: Node, responses: ReadonlySet<TsVariable>, source: SourceCode): boolean {
  const a = statusBound(left, responses, source);
  const b = statusBound(right, responses, source);
  return a === "minOk" && b === "maxOk" || a === "maxOk" && b === "minOk";
}

function statusBound(node: Node, responses: ReadonlySet<TsVariable>, source: SourceCode): "minOk" | "maxOk" | null {
  const parsed = statusComparison(unwrapChain(node), responses, source);
  if (parsed === null) return null;
  const { op, code } = parsed;
  if (op === ">=" && code === HTTP_OK_MIN || op === ">" && code === HTTP_OK_MIN - 1) return "minOk";
  if (op === "<" && code === HTTP_REDIRECT || op === "<=" && code === HTTP_REDIRECT - 1) return "maxOk";
  return null;
}

function statusComparison(
  node: Node,
  responses: ReadonlySet<TsVariable>,
  source: SourceCode,
): { readonly op: string; readonly code: number } | null {
  if (node.type !== "BinaryExpression") return null;
  const [left, right] = [unwrapChain(node.left), unwrapChain(node.right)];
  const leftStatus = isResponseMember(left, "status", responses, source);
  if (!leftStatus && !isResponseMember(right, "status", responses, source)) return null;
  const literal = leftStatus ? right : left;
  if (literal.type !== "Literal" || typeof literal.value !== "number") return null;
  const op = leftStatus ? node.operator : node.operator.replace("<", "~").replace(">", "<").replace("~", ">");
  return { op, code: literal.value };
}

function inFailedStatusSwitch(thrown: Node, responses: ReadonlySet<TsVariable>, source: SourceCode): boolean {
  for (let node = thrown, parent = parentOf(node); parent !== null && !isFunction(parent); node = parent, parent = parentOf(node)) {
    if (parent.type !== "SwitchCase") continue;
    const sw = parentOf(parent);
    if (sw?.type !== "SwitchStatement" || !isResponseMember(unwrapChain(sw.discriminant), "status", responses, source)) continue;
    if (parent.test !== null) {
      const val = unwrapChain(parent.test);
      if (val.type === "Literal" && typeof val.value === "number" && (val.value < HTTP_OK_MIN || val.value >= HTTP_REDIRECT)) return true;
    } else if (sw.cases.some((branch) => branch.test !== null && branch.test.type === "Literal" &&
      typeof branch.test.value === "number" && branch.test.value >= HTTP_OK_MIN && branch.test.value < HTTP_REDIRECT)) {
      return true;
    }
  }
  return false;
}

function responseOkLeaf(node: Node, responses: ReadonlySet<TsVariable>, source: SourceCode): boolean | null {
  if (isResponseMember(node, "ok", responses, source)) return true;
  const parsed = statusComparison(node, responses, source);
  return parsed === null ? null : statusOkPolarity(parsed.op, parsed.code);
}

function isResponseMember(node: Node, property: string, responses: ReadonlySet<TsVariable>, source: SourceCode): boolean {
  if (node.type !== "MemberExpression" || getPropertyName(node) !== property) return false;
  const response = variableOf(node.object, source);
  return response !== null && responses.has(response);
}

function variableOf(node: Node, source: SourceCode): TsVariable | null {
  const target = unwrapChain(node);
  return target.type === "Identifier" ? findVariable(source.getScope(target), target.name) : null;
}

function statusOkPolarity(op: string, code: number): boolean | null {
  const isOk = code >= HTTP_OK_MIN && code < HTTP_REDIRECT;
  switch (op) {
    case "===":
    case "==": return isOk ? null : false;
    case "!==":
    case "!=": return isOk ? false : null;
    case ">=": return code >= HTTP_REDIRECT ? false : null;
    case ">": return code >= HTTP_REDIRECT - 1 ? false : null;
    case "<": return code <= HTTP_OK_MIN ? false : code <= HTTP_ERROR ? true : null;
    case "<=": return code < HTTP_OK_MIN ? false : code < HTTP_ERROR ? true : null;
    default: return null;
  }
}
