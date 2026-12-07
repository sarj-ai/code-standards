/** @fileoverview prefer-required-prerequisite — encode unconditional prerequisites in execution signatures. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { ownsCallingConvention } from "./_contracts-owned-callable.js";

const NAME = "prefer-required-prerequisite";
const BUILTIN_ERRORS: ReadonlySet<string> = new Set(["Error", "TypeError", "RangeError"]);

interface AbsenceTest {
  readonly parameter: Identifier;
  readonly rejectsNull: boolean;
  readonly rejectsUndefined: boolean;
}

function unshadowed(identifier: Identifier, source: SourceCode): boolean {
  return (findVariable(source.getScope(identifier), identifier.name)?.defs.length ?? 0) === 0;
}

function absenceTest(test: Node, source: SourceCode): AbsenceTest | null {
  if (test.type === "UnaryExpression" && test.operator === "!" && test.argument.type === "Identifier") {
    return { parameter: test.argument, rejectsNull: true, rejectsUndefined: true };
  }
  return test.type === "BinaryExpression" ? binaryAbsenceTest(test, source) : null;
}

function binaryAbsenceTest(test: Extract<Node, { type: "BinaryExpression" }>, source: SourceCode): AbsenceTest | null {
  if (test.operator !== "===" && test.operator !== "==") return null;
  const left = test.left;
  const right = test.right;
  for (const [parameter, missing] of [[left, right], [right, left]] as const) {
    if (parameter.type !== "Identifier") continue;
    const matchesNull = missing.type === "Literal" && missing.value === null;
    const matchesUndefined = missing.type === "Identifier" && missing.name === "undefined" && unshadowed(missing, source);
    if (matchesNull || matchesUndefined) {
      return { parameter, rejectsNull: matchesNull || test.operator === "==", rejectsUndefined: matchesUndefined || test.operator === "==" };
    }
  }
  return null;
}

function throwsBuiltin(statement: ESTree.Statement, source: SourceCode): boolean {
  const body = statement.type === "BlockStatement" && statement.body.length === 1 ? statement.body[0] : statement;
  const error = body?.type === "ThrowStatement" ? body.argument : undefined;
  return error?.type === "NewExpression" && error.callee.type === "Identifier" &&
    BUILTIN_ERRORS.has(error.callee.name) && unshadowed(error.callee, source);
}

interface NullableObject {
  readonly present: ESTree.TSTypeReference | ESTree.TSTypeLiteral;
  readonly admitsNull: boolean;
  readonly admitsUndefined: boolean;
}

function nullableObject(annotation: ESTree.TSTypeAnnotation | null | undefined, optional: boolean): NullableObject | null {
  const type = annotation?.typeAnnotation;
  const members = type?.type === "TSUnionType" ? type.types : type === undefined ? [] : [type];
  const values = members.filter(member => member.type !== "TSNullKeyword" && member.type !== "TSUndefinedKeyword");
  const present = values.length === 1 ? values[0] : undefined;
  if (present?.type !== "TSTypeReference" && present?.type !== "TSTypeLiteral") return null;
  const admitsNull = members.some(member => member.type === "TSNullKeyword");
  const admitsUndefined = optional || members.some(member => member.type === "TSUndefinedKeyword");
  return admitsNull || admitsUndefined ? { present, admitsNull, admitsUndefined } : null;
}

function guardsAllAbsence(nullable: NullableObject, guard: AbsenceTest): boolean {
  return (!nullable.admitsNull || guard.rejectsNull) && (!nullable.admitsUndefined || guard.rejectsUndefined);
}

function narrowsParameter(body: readonly ESTree.Statement[], name: string): boolean {
  const tail = body.length === 2 ? body[1] : undefined;
  if (tail?.type !== "ReturnStatement" || tail.argument === null) return false;
  const returned = unwrapExpression(tail.argument);
  return returned.type === "Identifier" && returned.name === name;
}

function isValidationBoundary(
  node: ESTree.Function | ESTree.ArrowFunctionExpression,
  body: readonly ESTree.Statement[],
  nullable: NullableObject,
  name: string,
  source: SourceCode,
): boolean {
  if (node.type === "FunctionDeclaration" && node.id !== null && /^(?:assert|require|validate)[A-Z]/u.test(node.id.name) &&
    node.returnType?.typeAnnotation.type === "TSVoidKeyword" && body.filter(statement => statement.type === "IfStatement").length > 1) return true;
  const type = nullable.present;
  if (type.type !== "TSTypeReference" || type.typeName.type !== "Identifier" ||
    type.typeName.name !== "DurableObjectNamespace" || !unshadowed(type.typeName, source)) return false;
  const tail = body.length === 2 ? body[1] : undefined;
  const value = tail?.type === "ReturnStatement" ? tail.argument : null;
  return value?.type === "CallExpression" && value.callee.type === "MemberExpression" &&
    value.callee.object.type === "Identifier" && value.callee.object.name === name && getPropertyName(value.callee) === "getByName";
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Encode a required execution prerequisite in its parameter type.", url: docsUrl(NAME) },
    schema: [],
    messages: { prerequisite: "The opening guard rejects a missing `{{name}}`. Require the prerequisite at the execution boundary." },
  },
  createOnce(context) {
    function check(node: ESTree.Function | ESTree.ArrowFunctionExpression): void {
      const statements = node.body?.type === "BlockStatement" ? node.body.body : [];
      const first = statements[0];
      if (first?.type !== "IfStatement" || isPresent(first.alternate)) return;
      const source = context.sourceCode;
      const rejection = absenceTest(first.test, source);
      if (rejection === null || !throwsBuiltin(first.consequent, source)) return;
      const name = rejection.parameter.name;
      const parameter = node.params.find(candidate => candidate.type === "Identifier" && candidate.name === name);
      if (parameter?.type !== "Identifier") return;
      const nullable = nullableObject(parameter.typeAnnotation, Boolean(parameter.optional));
      if (nullable === null || !guardsAllAbsence(nullable, rejection) || narrowsParameter(statements, name) ||
        isValidationBoundary(node, statements, nullable, name, source)) return;
      const parent = parentOf(node);
      if (parent?.type === "MethodDefinition" && parent.kind === "constructor") return;
      const binding = source.getDeclaredVariables(node).find(variable => variable.name === name);
      if (binding === undefined || binding.references.some(reference => reference.isWrite()) ||
        !ownsCallingConvention(node, source)) return;
      context.report({ node: parameter, messageId: "prerequisite", data: { name } });
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      FunctionDeclaration: check,
      FunctionExpression: check,
      ArrowFunctionExpression: check,
    };
  },
});
