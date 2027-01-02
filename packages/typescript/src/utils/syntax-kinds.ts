/** @fileoverview syntax-kinds — the operators, node types and spellings that several rules look for. */

export const ARITHMETIC_OPERATORS: ReadonlySet<string> = new Set(["+", "-", "*", "/", "%", "**"]);
export const ASI_HAZARD_STARTS: ReadonlySet<string> = new Set(["(", "[", "`", "/", "+", "-"]);
export const COMPARISON_OPERATOR = /^(?:[!=]==?|[<>]=?)$/u;
export const CONSTANT_NAME = /^_?[A-Z][A-Z0-9_]*$/;
export const EQUALITY_OPERATORS: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
export const FUNCTION_TYPES: ReadonlySet<string> = new Set([
  "FunctionDeclaration",
  "FunctionExpression",
  "ArrowFunctionExpression",
]);
export const IDENTIFIER_NAME = /^[A-Za-z_$][\w$]*$/u;
export const JSX_DIRECTIVE = /@jsx(?:ImportSource|Runtime|Frag)?(?:\s|$)/iu;
export const LINE_TERMINATOR = /[\r\n\u2028\u2029]/u;
export const LOOP_TYPES: ReadonlySet<string> = new Set([
  "DoWhileStatement", "ForInStatement", "ForOfStatement", "ForStatement", "WhileStatement",
]);
export const STORAGE_ASSIGNMENT_OPERATORS: ReadonlySet<string> = new Set(["=", "&&=", "??=", "||="]);
export const TEST_OPERATOR = /^(?:[!=]==?|[<>]=?|in|instanceof)$/u;
