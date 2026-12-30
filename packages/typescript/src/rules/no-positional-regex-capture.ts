/** @fileoverview no-positional-regex-capture — Prefer named capture groups over multiple positional regex capture reads. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsDefinition, type TsReference, type TsVariable } from "../types.js";
import { forEachAstChild, isWrittenOrDeleted, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { isConstDeclaration, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, scopedStaticString } from "../utils/static-string.js";
import { findTypeBinding } from "../utils/type-binding.js";

const NAME = "no-positional-regex-capture";
const SUMMARY = "Prefer named capture groups over multiple positional regex capture reads.";

type RegexKind = "non-global" | "any" | "none";
type CallableNode = ESTree.Function | ESTree.ArrowFunctionExpression;
type WriteCheck = "match" | "nullish" | "other";

interface CaptureRead {
  readonly index: number;
  readonly site: Node;
}

interface MemberKey {
  readonly name: string;
  readonly isPrivate: boolean;
}

const MATCH_ALL_FIRST_PARAM_METHODS: ReadonlySet<string> = new Set([
  "map",
  "forEach",
  "flatMap",
  "filter",
  "some",
  "every",
  "find",
  "findLast",
  "findIndex",
  "findLastIndex",
]);

const MATCH_ALL_SECOND_PARAM_METHODS: ReadonlySet<string> = new Set(["reduce", "reduceRight"]);

const MATCH_ALL_PRESERVING_METHODS: ReadonlySet<string> = new Set([
  "filter",
  "slice",
  "toReversed",
  "toSorted",
  "toArray",
  "take",
  "drop",
]);

function unwrapValue(node: Node): Node {
  let current = unwrapExpression(node);
  while (current.type === "ChainExpression") current = unwrapExpression(current.expression);
  return current;
}

function positiveCaptureIndex(node: Node): number | null {
  const value = unwrapExpression(node);
  if (value.type !== "Literal" || typeof value.value !== "number") return null;
  return Number.isSafeInteger(value.value) && value.value >= 1 ? value.value : null;
}

function singleDef(variable: TsVariable): TsDefinition | null {
  const [only, extra] = variable.defs;
  return only !== undefined && extra === undefined ? only : null;
}

function isNullishLiteral(node: Node): boolean {
  const value = unwrapValue(node);
  return (value.type === "Literal" && value.value === null) ||
    (value.type === "Identifier" && value.name === "undefined") ||
    (value.type === "UnaryExpression" && value.operator === "void");
}

function isUnshadowedGlobalOrGlobalThis(node: Node, expected: string, source: SourceCode): boolean {
  const value = unwrapValue(node);
  if (value.type === "Identifier") return isUnshadowedGlobal(value, expected, source);
  return value.type === "MemberExpression" && !value.computed &&
    value.object.type === "Identifier" && isUnshadowedGlobal(value.object, "globalThis", source) &&
    value.property.type === "Identifier" && value.property.name === expected;
}

function isUnshadowedGlobal(identifier: Identifier, expected: string, source: SourceCode): boolean {
  return identifier.name === expected && (findVariable(source.getScope(identifier), expected)?.defs.length ?? 0) === 0;
}

function isUnshadowedTypeName(typeName: ESTree.TSTypeName, expected: string, source: SourceCode): boolean {
  if (typeName.type === "Identifier") {
    return typeName.name === expected && (findTypeBinding(source.getScope(typeName), expected)?.defs.length ?? 0) === 0;
  }
  return typeName.type === "TSQualifiedName" &&
    typeName.left.type === "Identifier" && typeName.left.name === "globalThis" &&
    typeName.right.name === expected &&
    (findTypeBinding(source.getScope(typeName.left), "globalThis")?.defs.length ?? 0) === 0;
}

function isRegExpType(node: ESTree.TSType | undefined, source: SourceCode): boolean {
  if (node == null) return false;
  if (node.type === "TSParenthesizedType") return isRegExpType(node.typeAnnotation, source);
  if (node.type === "TSUnionType") {
    let sawRegExp = false;
    for (const member of node.types) {
      if (member.type === "TSNullKeyword" || member.type === "TSUndefinedKeyword") continue;
      if (!isRegExpType(member, source)) return false;
      sawRegExp = true;
    }
    return sawRegExp;
  }
  return node.type === "TSTypeReference" && node.typeArguments == null &&
    isUnshadowedTypeName(node.typeName, "RegExp", source);
}

function isLikelyArrayIndex(node: Node, source: SourceCode): boolean {
  const value = unwrapValue(node);
  if (value.type === "Literal") return typeof value.value === "number";
  if (value.type === "TemplateLiteral" ||
    (value.type === "MemberExpression" && isUnshadowedGlobalOrGlobalThis(value.object, "Symbol", source))) {
    return false;
  }
  if (value.type !== "Identifier") return true;
  const variable = findVariable(source.getScope(value), value.name);
  const def = variable === null ? null : singleDef(variable);
  if (def === null) return true;
  if (def.name.type === "Identifier" && isNonNumericIndexAnnotation(def.name.typeAnnotation?.typeAnnotation)) {
    return false;
  }
  if (def.type !== "Variable" || def.node.type !== "VariableDeclarator" || def.node.init == null) return true;
  return !isSymbolOrStringInit(def.node.init, source);
}

function isNonNumericIndexAnnotation(ann: ESTree.TSType | undefined): boolean {
  return ann?.type === "TSSymbolKeyword" || ann?.type === "TSStringKeyword" ||
    (ann?.type === "TSTypeOperator" && ann.operator === "unique");
}

function isSymbolOrStringInit(init: Node, source: SourceCode): boolean {
  const value = unwrapValue(init);
  if (scopedStaticString(value, source) !== null) return true;
  if (value.type !== "CallExpression") return false;
  if (isUnshadowedGlobalOrGlobalThis(value.callee, "Symbol", source)) return true;
  const forMember = nonComputedMember(value.callee, "for");
  return forMember !== null && isUnshadowedGlobalOrGlobalThis(forMember.object, "Symbol", source);
}

function isStringType(node: ESTree.TSType | undefined): boolean {
  if (node == null) return false;
  if (node.type === "TSStringKeyword" || node.type === "TSTemplateLiteralType") return true;
  if (node.type === "TSLiteralType") return node.literal.type === "Literal" && typeof node.literal.value === "string";
  if (node.type === "TSParenthesizedType") return isStringType(node.typeAnnotation);
  if (node.type === "TSUnionType") return node.types.length > 0 && node.types.every((member) => isStringType(member));
  return false;
}

function isProvenStringExpression(node: Node, source: SourceCode, seenVars = new Set<TsVariable>()): boolean {
  const value = unwrapValue(node);
  if (scopedStaticString(value, source) !== null || value.type === "TemplateLiteral") return true;
  if (value.type === "BinaryExpression" && value.operator === "+") {
    return isProvenStringExpression(value.left, source, seenVars) ||
      isProvenStringExpression(value.right, source, seenVars);
  }
  if (value.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(value), value.name);
  if (variable === null || seenVars.has(variable)) return false;
  const def = singleDef(variable);
  if (def === null) return false;
  if (def.name.type === "Identifier" && isStringType(def.name.typeAnnotation?.typeAnnotation)) return true;
  if (def.type !== "Variable" || def.node.type !== "VariableDeclarator" ||
    def.node.init == null || !isConstDeclaration(parentOf(def.node)) || !stableValueBinding(variable)) return false;
  seenVars.add(variable);
  const result = isProvenStringExpression(def.node.init, source, seenVars);
  seenVars.delete(variable);
  return result;
}

function isRegexMatchType(node: ESTree.TSType | undefined, source: SourceCode): boolean {
  if (node == null) return false;
  if (node.type === "TSParenthesizedType") return isRegexMatchType(node.typeAnnotation, source);
  if (node.type === "TSUnionType") {
    let sawMatch = false;
    for (const member of node.types) {
      if (member.type === "TSNullKeyword" || member.type === "TSUndefinedKeyword") continue;
      if (!isRegexMatchType(member, source)) return false;
      sawMatch = true;
    }
    return sawMatch;
  }
  if (node.type !== "TSTypeReference") return false;
  const params = node.typeArguments?.params;
  if (params == null) {
    return isUnshadowedTypeName(node.typeName, "RegExpExecArray", source);
  }
  if (params.length === 1 &&
    (isUnshadowedTypeName(node.typeName, "Readonly", source) ||
      isUnshadowedTypeName(node.typeName, "NonNullable", source))) {
    return isRegexMatchType(params[0], source);
  }
  return false;
}

function nonComputedMember(node: Node, property: string): ESTree.MemberExpression | null {
  const value = unwrapValue(node);
  if (value.type !== "MemberExpression" || value.computed || value.property.type !== "Identifier") return null;
  return value.property.name === property ? value : null;
}

function singleArgument(call: ESTree.CallExpression): ESTree.Expression | null {
  const [only, extra] = call.arguments;
  if (only === undefined || extra !== undefined || only.type === "SpreadElement") return null;
  return only;
}

function asCallable(node: Node): CallableNode | null {
  return node.type === "FunctionDeclaration" || node.type === "FunctionExpression" || node.type === "ArrowFunctionExpression"
    ? node : null;
}

function collectReturnExpressions(fn: CallableNode, source: SourceCode): readonly (ESTree.Expression | null)[] {
  const body = fn.body;
  if (body == null) return [];
  if (body.type !== "BlockStatement") return [body];
  const returns: (ESTree.Expression | null)[] = [];
  function walk(node: Node): void {
    if (asCallable(node) !== null || node.type === "ClassDeclaration" || node.type === "ClassExpression") return;
    if (node.type === "ReturnStatement") {
      returns.push(node.argument);
      return;
    }
    forEachAstChild(node, source.visitorKeys, (child) => { walk(child); });
  }
  for (const statement of body.body) walk(statement);
  return returns;
}

function sameFileCallable(callee: Node, source: SourceCode): CallableNode | null {
  const value = unwrapValue(callee);
  if (value.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(value), value.name);
  const def = variable === null || !stableValueBinding(variable) ? null : singleDef(variable);
  const definition = def?.node;
  if (definition === undefined) return null;
  if (definition.type === "FunctionDeclaration") {
    return definition.async || definition.generator ? null : definition;
  }
  if (definition.type !== "VariableDeclarator" || definition.id.type !== "Identifier" ||
    definition.init == null || !isConstDeclaration(parentOf(definition))) return null;
  const init = unwrapValue(definition.init);
  if (init.type !== "FunctionExpression" && init.type !== "ArrowFunctionExpression") return null;
  return init.async || init.generator ? null : init;
}

function combineRegexKinds(kinds: readonly RegexKind[]): RegexKind {
  if (kinds.length === 0 || kinds.some((kind) => kind === "none")) return "none";
  return kinds.every((kind) => kind === "non-global") ? "non-global" : "any";
}

function localFunctionBinding(fn: CallableNode, source: SourceCode): TsVariable | null {
  if (fn.type === "FunctionDeclaration") {
    if (fn.id == null || isExportedDeclaration(fn)) return null;
    const variable = findVariable(source.getScope(fn.id), fn.id.name);
    const def = variable === null || !stableValueBinding(variable) ? null : singleDef(variable);
    return def?.node === fn ? variable : null;
  }
  const parent = parentOf(fn);
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier") return null;
  const declaration = parentOf(parent);
  if (declaration === null || !isConstDeclaration(declaration) || isExportedDeclaration(declaration)) return null;
  const variable = findVariable(source.getScope(parent.id), parent.id.name);
  const def = variable === null || !stableValueBinding(variable) ? null : singleDef(variable);
  return def?.node === parent ? variable : null;
}

function isExportedDeclaration(node: Node): boolean {
  const parent = parentOf(node);
  return parent?.type === "ExportNamedDeclaration" || parent?.type === "ExportDefaultDeclaration";
}

function directCallSites(variable: TsVariable): readonly ESTree.CallExpression[] | null {
  const calls: ESTree.CallExpression[] = [];
  for (const reference of variable.references) {
    if (reference.init === true || (reference.isTypeReference && !reference.isValueReference)) continue;
    const parent = parentOf(reference.identifier);
    if (parent?.type !== "CallExpression" || parent.callee !== reference.identifier) return null;
    calls.push(parent);
  }
  return calls.length > 0 ? calls : null;
}

function enclosingClass(node: Node): ESTree.Class | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type === "ClassDeclaration" || current.type === "ClassExpression") return current;
    if (current.type === "FunctionDeclaration" ||
      (current.type === "FunctionExpression" && !isClassMemberFunction(current))) return null;
  }
  return null;
}

function isClassMemberFunction(fn: Node): boolean {
  const parent = parentOf(fn);
  if (parent === null || (parent.type !== "MethodDefinition" && parent.type !== "PropertyDefinition")) return false;
  return parent.value === fn && parentOf(parent)?.type === "ClassBody";
}

function isInStaticClassMember(node: Node, cls: ESTree.Class): boolean {
  for (let current = parentOf(node); current !== null && current !== cls; current = parentOf(current)) {
    if (current.type === "StaticBlock") return true;
    if ((current.type === "MethodDefinition" || current.type === "PropertyDefinition") && parentOf(current) === cls.body) {
      return current.static;
    }
  }
  return false;
}

function sameFileClass(identifier: Identifier, source: SourceCode): ESTree.Class | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  const def = variable === null || !stableValueBinding(variable) ? null : singleDef(variable);
  const definition = def?.node;
  if (definition === undefined) return null;
  if (definition.type === "ClassDeclaration") return definition;
  if (definition.type !== "VariableDeclarator" || definition.id.type !== "Identifier" ||
    definition.init == null || !isConstDeclaration(parentOf(definition))) return null;
  const init = unwrapValue(definition.init);
  return init.type === "ClassExpression" ? init : null;
}

function isClassFieldMutated(cls: ESTree.Class, key: MemberKey, source: SourceCode): boolean {
  const expectedType = key.isPrivate ? "PrivateIdentifier" : "Identifier";
  return forEachAstChild(cls.body, source.visitorKeys, function visit(child): boolean {
    if (child.type === "MemberExpression" && isWrittenOrDeleted(child) && (
      (!child.computed && child.property.type === expectedType && child.property.name === key.name) ||
      (!key.isPrivate && child.computed && unwrapValue(child.object).type === "ThisExpression")
    )) {
      return true;
    }
    if (!key.isPrivate && child.type === "CallExpression") {
      const assignMember = nonComputedMember(child.callee, "assign");
      const firstArg = child.arguments[0];
      if (assignMember !== null && isUnshadowedGlobalOrGlobalThis(assignMember.object, "Object", source) &&
        firstArg !== undefined && firstArg.type !== "SpreadElement" && unwrapValue(firstArg).type === "ThisExpression") {
        return true;
      }
    }
    return forEachAstChild(child, source.visitorKeys, visit);
  });
}

function constructorParamProperty(
  element: ESTree.ClassElement,
  propertyName: string,
  source: SourceCode,
): boolean {
  if (element.type !== "MethodDefinition" || element.kind !== "constructor" ||
    element.value.type !== "FunctionExpression") return false;
  return element.value.params.some((param) => {
    if (param.type !== "TSParameterProperty") return false;
    const target = param.parameter.type === "AssignmentPattern" ? param.parameter.left : param.parameter;
    return target.type === "Identifier" && target.name === propertyName &&
      isRegExpType(target.typeAnnotation?.typeAnnotation, source);
  });
}

function resolveObjectTable(node: Node, source: SourceCode, tableDepth = 0): ESTree.ObjectExpression | null {
  const value = unwrapValue(node);
  const direct = unwrapFrozenObject(value, source);
  if (direct !== null) return direct;
  if (value.type === "Identifier") {
    const variable = findVariable(source.getScope(value), value.name);
    const def = variable === null || !stableValueBinding(variable) ? null : singleDef(variable);
    const definition = def?.node;
    if (definition?.type !== "VariableDeclarator" || definition.id.type !== "Identifier" ||
      definition.init == null || !isConstDeclaration(parentOf(definition)) ||
      variable === null) return null;
    const obj = unwrapFrozenObject(definition.init, source);
    if (obj === null) return null;
    const isFrozen = unwrapValue(definition.init) !== obj;
    return isObjectVariableMutated(variable, tableDepth, isFrozen) ? null : obj;
  }
  if (value.type === "MemberExpression" && !value.computed && value.property.type === "Identifier") {
    const parentObj = resolveObjectTable(value.object, source, tableDepth + 1);
    const propValue = parentObj === null ? null : findObjectPropertyValue(parentObj, value.property.name);
    return propValue === null ? null : unwrapFrozenObject(propValue, source);
  }
  return null;
}

function unwrapFrozenObject(node: Node, source: SourceCode): ESTree.ObjectExpression | null {
  let current = unwrapValue(node);
  while (current.type === "CallExpression") {
    const freezeMember = nonComputedMember(current.callee, "freeze");
    const arg = freezeMember !== null && isUnshadowedGlobalOrGlobalThis(freezeMember.object, "Object", source)
      ? singleArgument(current) : null;
    if (arg === null) break;
    current = unwrapValue(arg);
  }
  return current.type === "ObjectExpression" ? current : null;
}

function isObjectVariableMutated(variable: TsVariable, tableDepth: number, isFrozen: boolean): boolean {
  const rejectEscape = !isFrozen || tableDepth > 0;
  return variable.references.some((reference) => {
    if (reference.init === true || (reference.isTypeReference && !reference.isValueReference)) return false;
    let current = outerExpression(reference.identifier);
    let depth = 0;
    for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
      if (parent.type !== "MemberExpression" || parent.object !== current) {
        return rejectEscape && depth <= tableDepth;
      }
      if (isWrittenOrDeleted(parent)) return true;
      current = outerExpression(parent);
      depth++;
    }
    return rejectEscape && depth <= tableDepth;
  });
}

function findObjectPropertyValue(obj: ESTree.ObjectExpression, name: string): ESTree.Expression | null {
  for (let index = obj.properties.length - 1; index >= 0; index--) {
    const item = obj.properties[index];
    if (item === undefined) continue;
    if (item.type === "SpreadElement" || item.computed) return null;
    if (item.key.type === "Identifier" && item.key.name === name) {
      return item.kind === "init" && !item.method ? item.value : null;
    }
  }
  return null;
}

function memberKeyOf(member: ESTree.MemberExpression): MemberKey | null {
  if (member.computed) return null;
  if (member.property.type === "Identifier") return { name: member.property.name, isPrivate: false };
  if (member.property.type === "PrivateIdentifier") return { name: member.property.name, isPrivate: true };
  return null;
}

function assignmentRightIfValueWrite(reference: TsReference): ESTree.Expression | null {
  const parent = parentOf(reference.identifier);
  if (parent?.type !== "AssignmentExpression" || parent.left !== reference.identifier) return null;
  return parent.operator === "=" || parent.operator === "??=" || parent.operator === "||=" ? parent.right : null;
}

function createAnalyzer(source: SourceCode) {
  const regexVarCache = new Map<TsVariable, RegexKind>();
  const matchVarCache = new Map<TsVariable, boolean>();

  function regexKind(node: Node, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): RegexKind {
    const value = unwrapValue(node);
    if (value.type === "Literal") {
      if (!("regex" in value) || value.regex === undefined) return "none";
      return value.regex.flags.includes("g") ? "any" : "non-global";
    }
    if ((value.type === "NewExpression" || value.type === "CallExpression") &&
      isUnshadowedGlobalOrGlobalThis(value.callee, "RegExp", source)) {
      return regExpConstructorKind(value, seenVars, seenFuncs);
    }
    if (value.type === "Identifier") {
      const variable = findVariable(source.getScope(value), value.name);
      return variable === null ? "none" : regexVariableKind(variable, seenVars, seenFuncs);
    }
    if (value.type === "CallExpression") return regexCallReturnKind(value, seenVars, seenFuncs);
    if (value.type === "MemberExpression") return regexMemberKind(value, seenVars, seenFuncs);
    if (value.type === "ConditionalExpression") {
      return branchRegexKind([value.consequent, value.alternate], seenVars, seenFuncs);
    }
    if (value.type === "LogicalExpression" && (value.operator === "??" || value.operator === "||")) {
      return branchRegexKind([value.left, value.right], seenVars, seenFuncs);
    }
    return "none";
  }

  function regExpConstructorKind(
    node: ESTree.NewExpression | ESTree.CallExpression,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): RegexKind {
    if (node.arguments.length < 1 || node.arguments.length > 2) return "any";
    const [first, second] = node.arguments;
    if (first === undefined || first.type === "SpreadElement" || second?.type === "SpreadElement") return "any";
    if (second !== undefined) {
      const flags = scopedStaticString(second, source);
      return flags !== null && !flags.includes("g") ? "non-global" : "any";
    }
    const firstKind = regexKind(first, seenVars, seenFuncs);
    if (firstKind !== "none") return firstKind;
    return isProvenStringExpression(first, source) ? "non-global" : "any";
  }

  function branchRegexKind(branches: readonly Node[], seenVars: Set<TsVariable>, seenFuncs: Set<Node>): RegexKind {
    const kinds: RegexKind[] = [];
    for (const branch of branches) {
      if (isNullishLiteral(branch)) continue;
      kinds.push(regexKind(branch, seenVars, seenFuncs));
    }
    return combineRegexKinds(kinds);
  }

  function regexMemberKind(
    member: ESTree.MemberExpression,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): RegexKind {
    const key = memberKeyOf(member);
    if (key === null) return "none";
    const receiver = unwrapValue(member.object);
    if (receiver.type === "ThisExpression") {
      const cls = enclosingClass(member);
      if (cls === null) return "none";
      return classFieldRegexKind(cls, key, isInStaticClassMember(member, cls), seenVars, seenFuncs);
    }
    if (receiver.type === "Identifier") {
      const cls = sameFileClass(receiver, source);
      if (cls !== null) return classFieldRegexKind(cls, key, true, seenVars, seenFuncs);
    }
    if (key.isPrivate) return "none";
    const obj = resolveObjectTable(receiver, source);
    const propValue = obj === null ? null : findObjectPropertyValue(obj, key.name);
    return propValue === null ? "none" : regexKind(propValue, seenVars, seenFuncs);
  }

  function classFieldRegexKind(
    cls: ESTree.Class,
    key: MemberKey,
    staticOnly: boolean,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): RegexKind {
    for (const element of cls.body.body) {
      const fromProperty = propertyDefinitionRegexKind(cls, element, key, staticOnly, seenVars, seenFuncs);
      if (fromProperty !== null) return fromProperty;
      if (!staticOnly && !key.isPrivate && constructorParamProperty(element, key.name, source)) return "any";
    }
    return "none";
  }

  function propertyDefinitionRegexKind(
    cls: ESTree.Class,
    element: ESTree.ClassElement,
    key: MemberKey,
    staticOnly: boolean,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): RegexKind | null {
    if (element.type !== "PropertyDefinition" || element.computed || element.static !== staticOnly) return null;
    const expectedType = key.isPrivate ? "PrivateIdentifier" : "Identifier";
    if (element.key.type !== expectedType || element.key.name !== key.name) return null;
    const hasNonRegExpAnnotation = element.typeAnnotation != null &&
      !isRegExpType(element.typeAnnotation.typeAnnotation, source);
    if (hasNonRegExpAnnotation) return "none";
    const canTrustInit = (element.readonly || key.isPrivate) &&
      !isClassFieldMutated(cls, key, source);
    if (element.value !== null && canTrustInit) {
      const initKind = regexKind(element.value, seenVars, seenFuncs);
      if (initKind !== "none") {
        // A subclass may override a readonly RegExp with different flags.
        return key.isPrivate || element.accessibility === "private" ? initKind : "any";
      }
    }
    return isRegExpType(element.typeAnnotation?.typeAnnotation, source) ? "any" : "none";
  }

  function regexCallReturnKind(call: ESTree.CallExpression, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): RegexKind {
    const fn = sameFileCallable(call.callee, source);
    if (fn === null || seenFuncs.has(fn)) return "none";
    seenFuncs.add(fn);
    const returns = collectReturnExpressions(fn, source);
    const kinds: RegexKind[] = [];
    for (const expression of returns) {
      if (expression == null || isNullishLiteral(expression)) continue;
      kinds.push(regexKind(expression, seenVars, seenFuncs));
    }
    seenFuncs.delete(fn);
    const inferred = combineRegexKinds(kinds);
    if (inferred !== "none") return inferred;
    return isRegExpType(fn.returnType?.typeAnnotation, source) ? "any" : "none";
  }

  function regexVariableKind(variable: TsVariable, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): RegexKind {
    const cached = regexVarCache.get(variable);
    if (cached !== undefined) return cached;
    if (seenVars.has(variable)) return "none";
    seenVars.add(variable);
    const result = computeRegexVariableKind(variable, seenVars, seenFuncs);
    seenVars.delete(variable);
    regexVarCache.set(variable, result);
    return result;
  }

  function computeRegexVariableKind(variable: TsVariable, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): RegexKind {
    const def = singleDef(variable);
    if (def === null) return "none";
    if (def.type === "Parameter") return regexParameterKind(def.name, seenVars, seenFuncs);
    if (def.type !== "Variable") return "none";
    return regexDeclaratorKind(variable, def.node, seenVars, seenFuncs);
  }

  function regexParameterKind(paramId: Identifier, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): RegexKind {
    if (isRegExpType(paramId.typeAnnotation?.typeAnnotation, source)) return "any";
    const parent = parentOf(paramId);
    if (parent?.type === "AssignmentPattern" && parent.left === paramId &&
      paramId.typeAnnotation == null && regexKind(parent.right, seenVars, seenFuncs) !== "none") {
      return "any";
    }
    return "none";
  }

  function regexDeclaratorKind(
    variable: TsVariable,
    declarator: Node,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): RegexKind {
    if (declarator.type !== "VariableDeclarator" || declarator.id.type !== "Identifier") return "none";
    const typedAsRegExp = isRegExpType(declarator.id.typeAnnotation?.typeAnnotation, source);
    if (isConstDeclaration(parentOf(declarator)) && stableValueBinding(variable)) {
      const initKind = declarator.init == null ? "none" : regexKind(declarator.init, seenVars, seenFuncs);
      return initKind !== "none" ? initKind : typedAsRegExp ? "any" : "none";
    }
    if (typedAsRegExp) return "any";
    const writes = assignedExpressions(variable, declarator);
    if (writes === null) return "none";
    return branchRegexKind(writes, seenVars, seenFuncs) === "none" ? "none" : "any";
  }

  function assignedExpressions(variable: TsVariable, declarator: ESTree.VariableDeclarator): readonly Node[] | null {
    const expressions: Node[] = [];
    if (declarator.init != null) expressions.push(declarator.init);
    for (const reference of variable.references) {
      if (!reference.isWrite() || reference.init === true) continue;
      const right = assignmentRightIfValueWrite(reference);
      if (right === null) return null;
      expressions.push(right);
    }
    return expressions;
  }

  function isMatchAllIterable(node: Node, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): boolean {
    const value = unwrapValue(node);
    if (isMatchAllCall(value, seenFuncs)) return true;
    if (value.type === "ArrayExpression" && value.elements.length === 1) {
      const [only] = value.elements;
      return only?.type === "SpreadElement" && isMatchAllIterable(only.argument, seenVars, seenFuncs);
    }
    if (value.type === "CallExpression") return isMatchAllWrappedCall(value, seenVars, seenFuncs);
    if (value.type !== "Identifier") return false;
    const variable = findVariable(source.getScope(value), value.name);
    if (variable === null || seenVars.has(variable) || !stableValueBinding(variable)) return false;
    const declarator = singleDef(variable)?.node;
    if (declarator?.type !== "VariableDeclarator" || declarator.id.type !== "Identifier" ||
      declarator.init == null || !isConstDeclaration(parentOf(declarator))) return false;
    seenVars.add(variable);
    const result = isMatchAllIterable(declarator.init, seenVars, seenFuncs);
    seenVars.delete(variable);
    return result;
  }

  function isMatchAllCall(node: Node, seenFuncs: Set<Node>): boolean {
    const value = unwrapValue(node);
    if (value.type !== "CallExpression") return false;
    const matchAllMember = nonComputedMember(value.callee, "matchAll");
    if (matchAllMember === null || !isProvenStringExpression(matchAllMember.object, source)) return false;
    const arg = singleArgument(value);
    return arg !== null && regexKind(arg, new Set(), seenFuncs) !== "none";
  }

  function isMatchAllWrappedCall(
    call: ESTree.CallExpression,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): boolean {
    const fromMember = nonComputedMember(call.callee, "from");
    if (fromMember !== null && isUnshadowedGlobalOrGlobalThis(fromMember.object, "Array", source)) {
      const arg = singleArgument(call);
      return arg !== null && isMatchAllIterable(arg, seenVars, seenFuncs);
    }
    const callee = unwrapValue(call.callee);
    return callee.type === "MemberExpression" && !callee.computed && callee.property.type === "Identifier" &&
      MATCH_ALL_PRESERVING_METHODS.has(callee.property.name) && isMatchAllIterable(callee.object, seenVars, seenFuncs);
  }

  function isRegexMatchExpression(
    node: Node,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
    selfVar?: TsVariable,
  ): boolean {
    const value = unwrapValue(node);
    if (value.type === "CallExpression") return isRegexMatchCall(value, seenVars, seenFuncs);
    if (value.type === "MemberExpression") {
      return value.computed && isLikelyArrayIndex(value.property, source) &&
        isMatchAllIterable(value.object, new Set(), seenFuncs);
    }
    if (value.type === "Identifier") {
      const variable = findVariable(source.getScope(value), value.name);
      if (variable === null) return false;
      return variable === selfVar || isRegexMatchVariable(variable, seenVars, seenFuncs);
    }
    if (value.type === "LogicalExpression") {
      return value.operator === "&&"
        ? isRegexMatchExpression(value.right, seenVars, seenFuncs, selfVar)
        : branchesAreRegexMatch([value.left, value.right], seenVars, seenFuncs, selfVar);
    }
    if (value.type === "ConditionalExpression") {
      return branchesAreRegexMatch([value.consequent, value.alternate], seenVars, seenFuncs, selfVar);
    }
    return value.type === "AssignmentExpression" && value.operator === "=" &&
      isRegexMatchExpression(value.right, seenVars, seenFuncs, selfVar);
  }

  function isRegexMatchCall(
    call: ESTree.CallExpression,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): boolean {
    const arg = singleArgument(call);
    if (arg !== null) {
      const execMember = nonComputedMember(call.callee, "exec");
      if (execMember !== null && regexKind(execMember.object, new Set(), seenFuncs) !== "none") return true;
      const matchMember = nonComputedMember(call.callee, "match");
      if (matchMember !== null && isProvenStringExpression(matchMember.object, source) &&
        regexKind(arg, new Set(), seenFuncs) === "non-global") return true;
      const atMember = nonComputedMember(call.callee, "at");
      if (atMember !== null && isMatchAllIterable(atMember.object, new Set(), seenFuncs)) return true;
    }
    return isRegexMatchCallReturn(call, seenVars, seenFuncs);
  }

  function branchesAreRegexMatch(
    branches: readonly Node[],
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
    selfVar?: TsVariable,
  ): boolean {
    let sawMatch = false;
    for (const branch of branches) {
      if (isNullishLiteral(branch)) continue;
      if (!isRegexMatchExpression(branch, seenVars, seenFuncs, selfVar)) return false;
      sawMatch = true;
    }
    return sawMatch;
  }

  function isRegexMatchCallReturn(
    call: ESTree.CallExpression,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): boolean {
    const fn = sameFileCallable(call.callee, source);
    if (fn === null || seenFuncs.has(fn)) return false;
    if (isRegexMatchType(fn.returnType?.typeAnnotation, source)) return true;
    seenFuncs.add(fn);
    const returns = collectReturnExpressions(fn, source);
    let sawMatch = false;
    let valid = true;
    for (const expression of returns) {
      if (expression == null || isNullishLiteral(expression)) continue;
      if (!isRegexMatchExpression(expression, seenVars, seenFuncs)) {
        valid = false;
        break;
      }
      sawMatch = true;
    }
    seenFuncs.delete(fn);
    return valid && sawMatch;
  }

  function hasNonRegexWrites(variable: TsVariable, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): boolean {
    for (const reference of variable.references) {
      if (!reference.isWrite() || reference.init === true) continue;
      const right = assignmentRightIfValueWrite(reference);
      if (right === null || (!isNullishLiteral(right) && !isRegexMatchExpression(right, seenVars, seenFuncs, variable))) {
        return true;
      }
    }
    return false;
  }

  function isRegexMatchVariable(variable: TsVariable, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): boolean {
    const cached = matchVarCache.get(variable);
    if (cached !== undefined) return cached;
    if (seenVars.has(variable)) return false;
    seenVars.add(variable);
    const result = computeRegexMatchVariable(variable, seenVars, seenFuncs);
    seenVars.delete(variable);
    matchVarCache.set(variable, result);
    return result;
  }

  function computeRegexMatchVariable(variable: TsVariable, seenVars: Set<TsVariable>, seenFuncs: Set<Node>): boolean {
    const def = singleDef(variable);
    if (def === null) return false;
    if (def.type === "Parameter") return computeRegexMatchParameter(variable, def.name, def.node, seenVars, seenFuncs);
    if (def.type !== "Variable") return false;
    const declarator = def.node;
    if (declarator.type !== "VariableDeclarator" || declarator.id.type !== "Identifier") return false;
    const declaration = parentOf(declarator);
    const loop = declaration === null ? null : parentOf(declaration);
    if (loop?.type === "ForOfStatement" && loop.left === declaration) {
      return isMatchAllIterable(loop.right, new Set(), seenFuncs) && !hasNonRegexWrites(variable, seenVars, seenFuncs);
    }
    const hasMatchType = isRegexMatchType(declarator.id.typeAnnotation?.typeAnnotation, source);
    if (isConstDeclaration(declaration) && stableValueBinding(variable)) {
      return (declarator.init != null && isRegexMatchExpression(declarator.init, seenVars, seenFuncs)) || hasMatchType;
    }
    return hasMatchType || computeMutableRegexMatchVariable(variable, declarator, seenVars, seenFuncs);
  }

  function computeMutableRegexMatchVariable(
    variable: TsVariable,
    declarator: ESTree.VariableDeclarator,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): boolean {
    let sawProven = false;
    if (declarator.init != null && !isNullishLiteral(declarator.init)) {
      if (!isRegexMatchExpression(declarator.init, seenVars, seenFuncs, variable)) return false;
      sawProven = true;
    }
    for (const reference of variable.references) {
      if (!reference.isWrite() || reference.init === true) continue;
      const verdict = classifyMutableWrite(reference, variable, seenVars, seenFuncs);
      if (verdict === "other") return false;
      if (verdict === "match") sawProven = true;
    }
    return sawProven;
  }

  function classifyMutableWrite(
    reference: TsReference,
    variable: TsVariable,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): WriteCheck {
    const parent = parentOf(reference.identifier);
    if (parent?.type === "ForOfStatement" && parent.left === reference.identifier) {
      return isMatchAllIterable(parent.right, new Set(), seenFuncs) ? "match" : "other";
    }
    const right = assignmentRightIfValueWrite(reference);
    if (right === null) return "other";
    if (isNullishLiteral(right)) return "nullish";
    return isRegexMatchExpression(right, seenVars, seenFuncs, variable) ? "match" : "other";
  }

  function computeRegexMatchParameter(
    variable: TsVariable,
    paramId: Identifier,
    fnNode: Node,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): boolean {
    if (hasNonRegexWrites(variable, seenVars, seenFuncs)) return false;
    if (isRegexMatchType(paramId.typeAnnotation?.typeAnnotation, source)) return true;
    const fn = asCallable(fnNode);
    if (fn === null) return false;
    const paramIndex = fn.params.findIndex((param) =>
      param === paramId || (param.type === "AssignmentPattern" && param.left === paramId),
    );
    if (paramIndex === -1) return false;
    if (isMatchAllCallbackParam(fn, paramIndex, new Set(), seenFuncs)) return true;
    const fnBinding = localFunctionBinding(fn, source);
    const calls = fnBinding === null ? null : directCallSites(fnBinding);
    if (calls === null) return false;
    const offset = fn.params[0]?.type === "Identifier" && fn.params[0].name === "this" ? 1 : 0;
    const argIndex = paramIndex - offset;
    if (argIndex < 0) return false;
    return calls.every((call) => {
      if (call.arguments.slice(0, argIndex).some((item) => item.type === "SpreadElement")) return false;
      const arg = call.arguments[argIndex];
      return arg !== undefined && arg.type !== "SpreadElement" && isRegexMatchExpression(arg, seenVars, seenFuncs);
    });
  }

  function isMatchAllCallbackParam(
    fn: CallableNode,
    paramIndex: number,
    seenVars: Set<TsVariable>,
    seenFuncs: Set<Node>,
  ): boolean {
    const offset = fn.params[0]?.type === "Identifier" && fn.params[0].name === "this" ? 1 : 0;
    const runtimeIndex = paramIndex - offset;
    if (runtimeIndex < 0 || runtimeIndex > 1) return false;
    const call = parentOf(fn);
    if (call?.type !== "CallExpression") return false;
    const fromMember = nonComputedMember(call.callee, "from");
    if (fromMember !== null && isUnshadowedGlobalOrGlobalThis(fromMember.object, "Array", source)) {
      const [sourceIterable, mapper] = call.arguments;
      return runtimeIndex === 0 && mapper === fn && sourceIterable !== undefined &&
        sourceIterable.type !== "SpreadElement" && isMatchAllIterable(sourceIterable, seenVars, seenFuncs);
    }
    const callee = unwrapValue(call.callee);
    if (callee.type !== "MemberExpression" || callee.computed ||
      callee.property.type !== "Identifier" || call.arguments[0] !== fn) return false;
    const methodName = callee.property.name;
    const matchesPosition = runtimeIndex === 0
      ? MATCH_ALL_FIRST_PARAM_METHODS.has(methodName)
      : MATCH_ALL_SECOND_PARAM_METHODS.has(methodName);
    return matchesPosition && isMatchAllIterable(callee.object, seenVars, seenFuncs);
  }

  return {
    isRegexMatchVariable(variable: TsVariable): boolean {
      return isRegexMatchVariable(variable, new Set(), new Set());
    },
  };
}

function firstMultiCaptureRead(variable: TsVariable, reads: readonly CaptureRead[]): CaptureRead | null {
  const writeOffsets = variable.references
    .filter((reference) => reference.isWrite() && reference.init !== true)
    .map((reference) => reference.identifier.range[0])
    .sort((a, b) => a - b);
  if (writeOffsets.length === 0) {
    return new Set(reads.map((read) => read.index)).size >= 2 ? (reads[0] ?? null) : null;
  }
  const byEpoch = new Map<number, CaptureRead[]>();
  for (const read of reads) {
    const pos = read.site.range[0];
    let epoch = -1;
    for (const offset of writeOffsets) {
      if (offset <= pos) epoch = offset;
      else break;
    }
    const group = byEpoch.get(epoch) ?? [];
    group.push(read);
    byEpoch.set(epoch, group);
  }
  for (const group of byEpoch.values()) {
    if (new Set(group.map((read) => read.index)).size >= 2) return group[0] ?? null;
  }
  return null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      noPositionalRegexCapture:
        'Multiple positional regex captures are read from "{{name}}". Use named capture groups with `const { ... } = {{name}}.groups` after checking `{{name}}?.groups !== undefined`, or named array destructuring (`const [, first, second] = {{name}}`) for external patterns.',
    },
  },
  createOnce(context) {
    const readsByVariable = new Map<TsVariable, CaptureRead[]>();

    function recordRead(receiverNode: Node, index: number, site: Node): void {
      const receiver = unwrapValue(receiverNode);
      if (receiver.type !== "Identifier") return;
      const variable = findVariable(context.sourceCode.getScope(receiver), receiver.name);
      if (variable === null || singleDef(variable) === null) return;
      const reads = readsByVariable.get(variable) ?? [];
      reads.push({ index, site });
      readsByVariable.set(variable, reads);
    }

    return {
      before() {
        readsByVariable.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      MemberExpression(node) {
        if (!node.computed || isWrittenOrDeleted(node)) return;
        const index = positiveCaptureIndex(node.property);
        if (index !== null) recordRead(node.object, index, node);
      },
      CallExpression(node) {
        const arg = singleArgument(node);
        const index = arg === null ? null : positiveCaptureIndex(arg);
        if (index === null) return;
        const atMember = nonComputedMember(node.callee, "at");
        if (atMember !== null) recordRead(atMember.object, index, node);
      },
      "Program:exit"() {
        let analyzer: ReturnType<typeof createAnalyzer> | undefined;
        for (const [variable, reads] of readsByVariable) {
          const first = firstMultiCaptureRead(variable, reads);
          if (first === null) continue;
          analyzer ??= createAnalyzer(context.sourceCode);
          if (!analyzer.isRegexMatchVariable(variable)) continue;
          context.report({
            node: first.site,
            messageId: "noPositionalRegexCapture",
            data: { name: variable.name },
          });
        }
      },
    };
  },
});
