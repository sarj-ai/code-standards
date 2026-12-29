/**
 * @fileoverview prefer-readonly-component-props — Require readonly properties on exported React component prop contracts.
 */

import { createHash } from "node:crypto";
import type { Fixer, Suggestion } from "@oxlint/plugins";
import type { Node as TsNode, SourceFile, TypeNode } from "tsrs/ast";
import type { Symbol as TsSymbol, Type } from "tsrs/sync";

import { type Context, defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachAstChild, isErasedExpression, isWrittenOrDeleted, parentOf, unwrapExpression, type VisitorKeys } from "../utils/ast.js";
import { declarationNode, nativeTypes, type NativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { isImportedCall } from "./_import-binding.js";

const BASE_UI_RENDER = "@base-ui/react/use-render";
const RENDER_MODULES: ReadonlySet<string> = new Set([BASE_UI_RENDER]);
const RENDER_HOOKS: ReadonlySet<string> = new Set(["useRender"]);
const NAME = "prefer-readonly-component-props";
const DESCRIPTION = "Require readonly properties on exported React component prop contracts.";
const PROPS_NAME_PATTERN = /^(?:[A-Z][A-Za-z0-9]*)?Props$/u;
const PASCAL_CASE_PATTERN = /^[A-Z][A-Za-z0-9]*$/u;
const NON_TS_JS_EXT = /\.[cm]?jsx?$/i;
const NON_JSX_TS_EXT = /\.[cm]?ts$/i;
const NO_DEFAULT_LIB = /^\/\s*<reference\b[^>]*\bno-default-lib\s*=\s*["']true["']/u;
const JSX_DIRECTIVE = /@jsx(?:ImportSource|Runtime|Frag)?(?:\s|$)/iu;
// @types/react 19.3.3 index.d.ts. Its managed attributes preserve plain function props.
const REACT_DECLARATION_SHA256 = "1b275182d00cb42b6420064dc5c2f586939d05e3abbe3aad0d3e5f370e1a78aa";
const verifiedReactDeclarations = new WeakMap<SourceFile, boolean>();
const DOM_GLOBALS: ReadonlySet<string> = new Set(["document", "window"]);
const FC_TYPE_NAMES: ReadonlySet<string> = new Set([
  "FC",
  "FunctionComponent",
  "VFC",
  "VoidFunctionComponent",
  "SFC",
  "StatelessComponent",
]);
const PRESERVING_UTILITY_TYPES: ReadonlySet<string> = new Set([
  "Partial",
  "Required",
  "Pick",
  "Omit",
  "NonNullable",
  "Readonly",
]);

interface PropsWriteTarget {
  readonly param?: TsVariable | undefined;
  readonly restParam?: TsVariable | undefined;
  readonly typeNames?: ReadonlySet<string> | undefined;
}

type PropsDeclaration = ESTree.TSInterfaceDeclaration | ESTree.TSTypeAliasDeclaration;
type ComponentFunction = ESTree.Function | ESTree.ArrowFunctionExpression;

interface TopLevelPropsDecl {
  readonly decl: PropsDeclaration;
  readonly exported: boolean;
}

interface UnwrappedComponent {
  readonly fn: ComponentFunction;
  readonly forwardRefPropsType: ESTree.TSType | undefined;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    hasSuggestions: true,
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [{
      type: "object",
      properties: { fixStyle: { enum: ["property", "private-wrapper"] } },
      additionalProperties: false,
    }],
    messages: {
      mutableComponentProp:
        "Mark React component prop `{{name}}` as `readonly` (or wrap the props type in `Readonly<...>`) so props remain immutable.",
      wrapProps: "Wrap the whole props literal in `Readonly<...>`.",
    },
  },
  createOnce(context) {
    const declarations = new Map<string, TopLevelPropsDecl[]>();
    const exportedPropsNames = new Set<string>();
    // A shared prop type needs manual review if any renderer may write through a dynamic key.
    const componentParamTypes = new Map<string, boolean>();
    const reported = new Set<ESTree.TSPropertySignature>();
    let allowJsx = false;
    let writtenNames: ReadonlySet<string> | null = null;

    function inspectStatement(statement: ESTree.Statement): void {
      if (statement.type === "ExportNamedDeclaration") {
        inspectExportNamed(statement);
        return;
      }
      if (statement.type === "ExportDefaultDeclaration") {
        inspectExportDefault(statement);
        return;
      }
      if (
        statement.type === "TSInterfaceDeclaration" ||
        statement.type === "TSTypeAliasDeclaration" ||
        statement.type === "FunctionDeclaration" ||
        statement.type === "VariableDeclaration"
      ) {
        inspectDeclaration(statement, false);
      }
    }

    function inspectExportNamed(statement: ESTree.ExportNamedDeclaration): void {
      const { declaration } = statement;
      if (declaration !== null) {
        inspectDeclaration(declaration, true);
        return;
      }
      if (statement.source !== null) return;
      for (const specifier of statement.specifiers) {
        if (specifier.local.type !== "Identifier") continue;
        const exportedAsProps =
          PROPS_NAME_PATTERN.test(specifier.local.name) ||
          (specifier.exported.type === "Identifier" && PROPS_NAME_PATTERN.test(specifier.exported.name));
        if (exportedAsProps) exportedPropsNames.add(specifier.local.name);
      }
    }

    function inspectExportDefault(statement: ESTree.ExportDefaultDeclaration): void {
      const { declaration } = statement;
      if (declaration.type === "TSInterfaceDeclaration") {
        recordDeclaration(declaration, true);
        return;
      }
      if (!allowJsx) return;
      if (declaration.type === "FunctionDeclaration") {
        inspectFunctionDeclaration(declaration, true);
        return;
      }
      if (
        declaration.type === "ArrowFunctionExpression" ||
        declaration.type === "FunctionExpression" ||
        declaration.type === "CallExpression" ||
        declaration.type === "TSAsExpression" ||
        declaration.type === "TSSatisfiesExpression" ||
        declaration.type === "TSNonNullExpression"
      ) {
        const unwrapped = unwrapComponentInit(declaration);
        if (unwrapped !== null) {
          inspectComponent(unwrapped.fn, unwrapped.forwardRefPropsType);
        }
      }
    }

    function inspectDeclaration(declaration: ESTree.Declaration, exported: boolean): void {
      if (declaration.type === "TSInterfaceDeclaration" || declaration.type === "TSTypeAliasDeclaration") {
        recordDeclaration(declaration, exported);
        return;
      }
      if (!allowJsx) return;
      if (declaration.type === "FunctionDeclaration") {
        inspectFunctionDeclaration(declaration, false);
        return;
      }
      if (declaration.type === "VariableDeclaration") {
        inspectVariableDeclaration(declaration);
      }
    }

    function recordDeclaration(decl: PropsDeclaration, exported: boolean): void {
      if (decl.declare) return;
      const name = decl.id.name;
      const existing = declarations.get(name);
      if (existing === undefined) {
        declarations.set(name, [{ decl, exported }]);
        return;
      }
      existing.push({ decl, exported });
    }

    function inspectFunctionDeclaration(node: ESTree.Function, isDefaultExport: boolean): void {
      const isComponentName = node.id === null ? isDefaultExport : PASCAL_CASE_PATTERN.test(node.id.name);
      if (!isComponentName) return;
      inspectComponent(node, undefined);
    }

    function inspectVariableDeclaration(declaration: ESTree.VariableDeclaration): void {
      for (const declarator of declaration.declarations) {
        if (declarator.id.type !== "Identifier" || !PASCAL_CASE_PATTERN.test(declarator.id.name)) continue;
        const unwrapped = unwrapComponentInit(declarator.init);
        if (unwrapped === null) continue;
        const extraPropType = unwrapped.forwardRefPropsType ?? fcPropsType(declarator.id);
        inspectComponent(unwrapped.fn, extraPropType);
      }
    }

    function inspectComponent(fn: ComponentFunction, extraPropType: ESTree.TSType | undefined): void {
      const paramType = firstParamType(fn.params);
      if (fn.body == null || (!hasInspectableType(paramType) && !hasInspectableType(extraPropType))) return;
      const source = context.sourceCode;
      const hasJsx = containsJsx(fn.body, source.visitorKeys);
      if (!hasJsx && !returnsBaseUiElement(source, fn.body)) return;
      const target = firstParamTarget(source, fn);
      const keepMutable = (target.param !== undefined || target.restParam !== undefined) &&
        writesPropsByKey(source, fn.body, target);
      if (paramType !== undefined) inspectTypeNode({ typeNode: paramType, collectRefs: true, keepMutable });
      if (extraPropType !== undefined) inspectTypeNode({ typeNode: extraPropType, collectRefs: true, keepMutable });
    }

    function isPropsContract(name: string, exported: boolean): boolean {
      return (exported && PROPS_NAME_PATTERN.test(name)) || exportedPropsNames.has(name) || componentParamTypes.has(name);
    }

    function inspectRecordedDeclarations(): void {
      const contracts = new Set([...declarations].flatMap(([name, entries]) => entries.some(({ exported }) => isPropsContract(name, exported)) ? [name] : []));
      const tracked = contracts.size > 0 ? expandPropTypeNames(contracts, declarations, context.sourceCode) : contracts;
      const writtenByKey = tracked.size > 0 && writesPropsByKey(context.sourceCode, context.sourceCode.ast, { typeNames: tracked });
      for (const [name, entries] of declarations) {
        for (const { decl, exported } of entries) {
          if (!isPropsContract(name, exported)) continue;
          const keepMutable = writtenByKey || componentParamTypes.get(name) === true;
          if (decl.type === "TSInterfaceDeclaration") {
            reportMutableMembers(decl.body.body, undefined, keepMutable);
          } else {
            inspectTypeNode({ typeNode: decl.typeAnnotation, collectRefs: false, keepMutable });
          }
        }
      }
    }

    function inspectTypeNode({ typeNode, collectRefs, keepMutable = false }: { typeNode: ESTree.TSType; collectRefs: boolean; keepMutable?: boolean | undefined }): void {
      if (isReadonlyWrapped(typeNode)) return;
      if (typeNode.type === "TSTypeLiteral") {
        reportMutableMembers(typeNode.members, typeNode, keepMutable);
        return;
      }
      if (typeNode.type === "TSParenthesizedType") {
        inspectTypeNode({ typeNode: typeNode.typeAnnotation, collectRefs, keepMutable });
        return;
      }
      if (typeNode.type === "TSIntersectionType" || typeNode.type === "TSUnionType") {
        for (const branch of typeNode.types) inspectTypeNode({ typeNode: branch, collectRefs, keepMutable });
        return;
      }
      if (typeNode.type !== "TSTypeReference") return;
      if (isPropsWithChildren(typeNode.typeName)) {
        const wrapped = typeNode.typeArguments?.params[0];
        if (wrapped !== undefined) inspectTypeNode({ typeNode: wrapped, collectRefs, keepMutable });
        return;
      }
      if (collectRefs && typeNode.typeName.type === "Identifier") {
        const { name } = typeNode.typeName;
        if (enclosingFunction(typeNode)?.typeParameters?.params.some((parameter) => parameter.name.name === name)) return;
        componentParamTypes.set(name, keepMutable || componentParamTypes.get(name) === true);
      }
    }

    function reportMutableMembers(members: readonly ESTree.TSSignature[], literal?: ESTree.TSTypeLiteral, keepMutable = false): void {
      const source = context.sourceCode;
      const fixOptions = context.options[0] as { readonly fixStyle?: string } | undefined;
      const preferWrapper = fixOptions?.fixStyle === "private-wrapper";
      let wrapper: Suggestion | null | undefined;
      for (const member of members) {
        if (member.type !== "TSPropertySignature" || member.readonly || member.computed || reported.has(member)) {
          continue;
        }
        reported.add(member);
        const name = member.key.type === "Identifier" ? member.key.name : source.getText(member.key);
        const writtenName = member.key.type === "Literal" ? String(member.key.value) : name;
        writtenNames ??= writtenMemberNames(source);
        const firstFinding = wrapper === undefined;
        if (firstFinding) wrapper = keepMutable || literal === undefined ? null : readonlyWrapperSuggestion(literal, context) ?? null;
        const fixable = !(preferWrapper && wrapper) && !writtenNames.has(writtenName) && !keepMutable;
        context.report({
          node: member,
          messageId: "mutableComponentProp",
          data: { name },
          ...(fixable && ({ fix: (fixer: Fixer) => fixer.insertTextBefore(member.key, "readonly ") })),
          ...(!!(firstFinding && wrapper) && ({ suggest: [wrapper] })),
        });
      }
    }

    return {
      before() {
        declarations.clear();
        exportedPropsNames.clear();
        componentParamTypes.clear();
        reported.clear();
        writtenNames = null;
        const text = context.sourceCode.text;
        if (isTestFile(context) || isGeneratedFile(context, text) || NON_TS_JS_EXT.test(context.filename)) {
          return false;
        }
        allowJsx = !NON_JSX_TS_EXT.test(context.filename);
        if (!allowJsx) return text.includes("Props") && text.includes("export");
        return text.includes("<") || text.includes("Props") || text.includes(BASE_UI_RENDER);
      },
      Program(program) {
        for (const statement of program.body) inspectStatement(statement);
        inspectRecordedDeclarations();
      },
    };
  },
});

/** Every property name this file assigns, updates or deletes on some object: a `readonly` there may no longer compile. */
function writtenMemberNames(source: SourceCode): ReadonlySet<string> {
  const names = new Set<string>();
  const visit = (node: Node): void => {
    if (node.type === "MemberExpression" && isWrittenOrDeleted(node) && !isDomValue(node.object, source)) names.add(staticPropertyName(node, source) ?? source.getText(node.property));
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(source.ast);
  return names;
}

/** Detect dynamic key writes targeting a component's props parameter, local aliases, or tracked prop types. */
function writesPropsByKey(source: SourceCode, root: Node, target: PropsWriteTarget): boolean {
  const visit = (node: Node): boolean => {
    if (
      node.type === "MemberExpression" &&
      node.computed &&
      isWrittenOrDeleted(node) &&
      staticPropertyName(node, source) === null &&
      exprIsPropsTarget(node.object, source, target, new Set())
    ) {
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  };
  return visit(root);
}

/** Include top-level interfaces and type aliases in this file that inherit or preserve readonly from tracked props. */
function expandPropTypeNames(
  contracts: ReadonlySet<string>,
  declarations: ReadonlyMap<string, readonly TopLevelPropsDecl[]>,
  source: SourceCode,
): ReadonlySet<string> {
  const expanded = new Set(contracts);
  let changed = true;
  while (changed) {
    changed = false;
    const target: PropsWriteTarget = { typeNames: expanded };
    for (const [name, entries] of declarations) {
      if (expanded.has(name)) continue;
      if (entries.some(({ decl }) => derivesFromPropType(decl, source, target))) {
        expanded.add(name);
        changed = true;
      }
    }
  }
  return expanded;
}

function derivesFromPropType(decl: PropsDeclaration, source: SourceCode, target: PropsWriteTarget): boolean {
  if (decl.type === "TSInterfaceDeclaration") {
    return decl.extends.some(
      (heritage) => heritage.expression.type === "Identifier" && target.typeNames?.has(heritage.expression.name) === true,
    );
  }
  return referencesPropsType(decl.typeAnnotation, source, target, new Set());
}

function firstParamTarget(source: SourceCode, fn: ComponentFunction): PropsWriteTarget {
  const first = fn.params[0];
  if (first === undefined) return {};
  const binding = first.type === "AssignmentPattern" ? first.left : first;
  if (binding.type === "Identifier") {
    const param = findDeclaredVariable(source, fn, binding);
    return param === undefined ? {} : { param };
  }
  if (binding.type === "RestElement" && binding.argument.type === "Identifier") {
    const restParam = findDeclaredVariable(source, fn, binding.argument);
    return restParam === undefined ? {} : { restParam };
  }
  return {};
}

function findDeclaredVariable(source: SourceCode, owner: Node, id: ESTree.BindingIdentifier): TsVariable | undefined {
  return (source.getDeclaredVariables(owner) as TsVariable[]).find((variable) =>
    variable.identifiers.some((identifier) => identifier === id),
  );
}

function exprIsPropsTarget(
  node: Node,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
): boolean {
  let current = node;
  while (isErasedExpression(current)) {
    if (
      (current.type === "TSAsExpression" ||
        current.type === "TSSatisfiesExpression" ||
        current.type === "TSTypeAssertion") &&
      referencesPropsType(current.typeAnnotation, source, target, seen)
    ) {
      return true;
    }
    current = current.expression;
  }
  if (current.type === "ChainExpression") {
    return exprIsPropsTarget(current.expression, source, target, seen);
  }
  if (current.type === "Identifier") {
    const variable = findVariable(source.getScope(current), current.name);
    return variable !== null && variableIsPropsTarget(variable, source, target, seen);
  }
  if (current.type === "ConditionalExpression") {
    return (
      exprIsPropsTarget(current.consequent, source, target, seen) ||
      exprIsPropsTarget(current.alternate, source, target, seen)
    );
  }
  if (current.type === "LogicalExpression") {
    return (
      exprIsPropsTarget(current.left, source, target, seen) ||
      exprIsPropsTarget(current.right, source, target, seen)
    );
  }
  if (current.type === "SequenceExpression") {
    const last = current.expressions.at(-1);
    return last !== undefined && exprIsPropsTarget(last, source, target, seen);
  }
  if (current.type === "AssignmentExpression") {
    return exprIsPropsTarget(current.right, source, target, seen);
  }
  if (current.type === "CallExpression") {
    const callee = unwrapExpression(current.callee);
    const firstArg = current.arguments[0];
    return (
      callee.type === "Identifier" &&
      callee.name === "structuredClone" &&
      firstArg !== undefined &&
      firstArg.type !== "SpreadElement" &&
      exprIsPropsTarget(firstArg, source, target, seen)
    );
  }
  return current.type === "MemberExpression" && current.computed &&
    elementIsPropsTarget(current.object, source, target, seen, new Set());
}

function variableIsPropsTarget(
  variable: TsVariable,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
): boolean {
  if (variable === target.param) return true;
  if (seen.has(variable)) return false;
  seen.add(variable);
  return (
    variableHasPropsAnnotation(variable, source, target, seen) ||
    variableInitializedFromProps(variable, source, target, seen) ||
    variableAssignedFromProps(variable, source, target, seen)
  );
}

function variableHasPropsAnnotation(
  variable: TsVariable,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
): boolean {
  return variable.identifiers.some(
    (identifier) =>
      identifier.type === "Identifier" &&
      identifier.typeAnnotation != null &&
      referencesPropsType(identifier.typeAnnotation.typeAnnotation, source, target, seen),
  );
}

function variableInitializedFromProps(
  variable: TsVariable,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
): boolean {
  for (const def of variable.defs) {
    if (def.node.type !== "VariableDeclarator" || def.node.id !== def.name) continue;
    if (def.node.init !== null && exprIsPropsTarget(def.node.init, source, target, seen)) return true;
    const decl = parentOf(def.node);
    const loop = decl?.type === "VariableDeclaration" ? parentOf(decl) : null;
    if (
      loop?.type === "ForOfStatement" &&
      loop.left === decl &&
      elementIsPropsTarget(loop.right, source, target, seen, new Set())
    ) {
      return true;
    }
  }
  return false;
}

function variableAssignedFromProps(
  variable: TsVariable,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
): boolean {
  return variable.references.some((reference) => {
    if (!reference.isWrite()) return false;
    const parent = parentOf(reference.identifier);
    return (
      parent?.type === "AssignmentExpression" &&
      parent.left === reference.identifier &&
      exprIsPropsTarget(parent.right, source, target, seen)
    );
  });
}

function elementIsPropsTarget(
  node: Node,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
  seenElements: Set<TsVariable>,
): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") {
    return elementIsPropsTarget(expr.expression, source, target, seen, seenElements);
  }
  if (expr.type === "ArrayExpression") {
    return expr.elements.some((element) => {
      if (element === null) return false;
      return element.type === "SpreadElement"
        ? elementIsPropsTarget(element.argument, source, target, seen, seenElements)
        : exprIsPropsTarget(element, source, target, seen);
    });
  }
  if (expr.type === "ConditionalExpression") {
    return (
      elementIsPropsTarget(expr.consequent, source, target, seen, seenElements) ||
      elementIsPropsTarget(expr.alternate, source, target, seen, seenElements)
    );
  }
  if (expr.type === "LogicalExpression") {
    return (
      elementIsPropsTarget(expr.left, source, target, seen, seenElements) ||
      elementIsPropsTarget(expr.right, source, target, seen, seenElements)
    );
  }
  if (expr.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(expr), expr.name);
  if (variable === null) return false;
  if (variable === target.restParam) return true;
  if (seenElements.has(variable)) return false;
  seenElements.add(variable);
  return variableHoldsPropsElements(variable, source, target, seen, seenElements);
}

function variableHoldsPropsElements(
  variable: TsVariable,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
  seenElements: Set<TsVariable>,
): boolean {
  return (
    variable.identifiers.some(
      (identifier) =>
        identifier.type === "Identifier" &&
        identifier.typeAnnotation != null &&
        referencesPropsElementType(identifier.typeAnnotation.typeAnnotation, source, target, seen),
    ) ||
    variable.defs.some(
      (def) =>
        def.node.type === "VariableDeclarator" &&
        def.node.id === def.name &&
        def.node.init !== null &&
        elementIsPropsTarget(def.node.init, source, target, seen, seenElements),
    ) ||
    variable.references.some((reference) => {
      if (!reference.isWrite()) return false;
      const parent = parentOf(reference.identifier);
      return (
        parent?.type === "AssignmentExpression" &&
        parent.left === reference.identifier &&
        elementIsPropsTarget(parent.right, source, target, seen, seenElements)
      );
    })
  );
}

/** `BoxProps`, `typeof p`, or readonly-preserving wrappers like `Partial<BoxProps>`, not lists or lookups. */
function referencesPropsType(
  type: ESTree.TSType,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
): boolean {
  if (type.type === "TSParenthesizedType") {
    return referencesPropsType(type.typeAnnotation, source, target, seen);
  }
  if (type.type === "TSUnionType" || type.type === "TSIntersectionType") {
    return type.types.some((branch) => referencesPropsType(branch, source, target, seen));
  }
  if (type.type === "TSTypeQuery") {
    if (type.exprName.type !== "Identifier") return false;
    const variable = findVariable(source.getScope(type.exprName), type.exprName.name);
    return variable !== null && variableIsPropsTarget(variable, source, target, seen);
  }
  if (type.type !== "TSTypeReference") return false;
  if (isPropsWithChildren(type.typeName)) {
    const wrapped = type.typeArguments?.params[0];
    return wrapped !== undefined && referencesPropsType(wrapped, source, target, seen);
  }
  if (type.typeName.type !== "Identifier") return false;
  if (target.typeNames?.has(type.typeName.name) === true) return true;
  const wrapped = type.typeArguments?.params[0];
  return (
    wrapped !== undefined &&
    PRESERVING_UTILITY_TYPES.has(type.typeName.name) &&
    referencesPropsType(wrapped, source, target, seen)
  );
}

/** Arrays, tuples, or records whose elements hold a tracked props contract (`RowProps[]`, `Record<string, RowProps>`). */
function referencesPropsElementType(
  type: ESTree.TSType,
  source: SourceCode,
  target: PropsWriteTarget,
  seen: Set<TsVariable>,
): boolean {
  if (type.type === "TSParenthesizedType") {
    return referencesPropsElementType(type.typeAnnotation, source, target, seen);
  }
  if (type.type === "TSUnionType" || type.type === "TSIntersectionType") {
    return type.types.some((branch) => referencesPropsElementType(branch, source, target, seen));
  }
  if (type.type === "TSArrayType") {
    return referencesPropsType(type.elementType, source, target, seen);
  }
  if (type.type === "TSTupleType") {
    return type.elementTypes.some((element) => {
      const member = element.type === "TSNamedTupleMember" ? element.elementType : element;
      if (member.type === "TSOptionalType") {
        return referencesPropsType(member.typeAnnotation, source, target, seen);
      }
      if (member.type === "TSRestType") {
        return referencesPropsElementType(member.typeAnnotation, source, target, seen);
      }
      return referencesPropsType(member, source, target, seen);
    });
  }
  if (type.type !== "TSTypeReference" || type.typeName.type !== "Identifier") return false;
  const params = type.typeArguments?.params ?? [];
  if (type.typeName.name === "Array" || type.typeName.name === "ReadonlyArray") {
    return params[0] !== undefined && referencesPropsType(params[0], source, target, seen);
  }
  if (type.typeName.name === "Record") {
    return params[1] !== undefined && referencesPropsType(params[1], source, target, seen);
  }
  return false;
}

/** `document.title`, or a const made with `document.createElement(…)` or `new URL(…)`: a platform type, not a props contract. */
function isDomValue(object: Node, source: SourceCode): boolean {
  let value = unwrapExpression(object);
  while (value.type === "MemberExpression") value = unwrapExpression(value.object);
  if (value.type !== "Identifier") return false;
  if (DOM_GLOBALS.has(value.name)) return (findVariable(source.getScope(value), value.name)?.defs.length ?? 0) === 0;
  const declared = stableConstInitializer(source, value)?.declaration;
  if (declared === undefined || declared.id.typeAnnotation != null) return false;
  if (declared.init?.type === "NewExpression") {
    const { callee } = declared.init;
    return callee.type === "Identifier" && (findVariable(source.getScope(callee), callee.name)?.defs.length ?? 0) === 0;
  }
  return declared.init?.type === "CallExpression" && source.getText(declared.init.callee).startsWith("document.createElement");
}

function readonlyWrapperSuggestion(literal: ESTree.TSTypeLiteral, context: Context): Suggestion | undefined {
  const source = context.sourceCode;
  if (!canWrapLiteral(literal, source)) return undefined;
  const tags = privateJsxTags(literal, source);
  if (tags === undefined) return undefined;
  const builtin = tsrsServices(context)?.run((file) => {
    const native = nativeTypes(file);
    const location = native.node(literal);
    return location !== undefined && native.ast.isExternalModule(native.source) &&
      file.program.getCompilerOptions()["noLib"] !== true &&
      jsxPreservesProps(native, tags) &&
      resolvesStandardReadonly(native, location);
  });
  if (builtin !== true) return undefined;
  return { messageId: "wrapProps", fix: (fixer) => fixer.replaceText(literal, `Readonly<${source.getText(literal)}>`) };
}

function canWrapLiteral(literal: ESTree.TSTypeLiteral, source: SourceCode): boolean {
  const { start, end } = literal.loc;
  return end.line > start.line &&
    literal.members.every((member) => {
      // Readonly<infer T> can recover existing modifiers from the wrapped input.
      if (member.type !== "TSPropertySignature" || member.readonly || member.computed ||
        member.loc.start.line <= start.line || member.loc.end.line >= end.line) return false;
      let type = member.typeAnnotation?.typeAnnotation;
      while (type?.type === "TSParenthesizedType") type = type.typeAnnotation;
      return type?.type !== "TSTypeOperator" || type.operator !== "unique";
    }) &&
    source.getCommentsInside(literal).length === 0 &&
    source.getDisableDirectives().directives.length === 0 &&
    !source.getAllComments().some((comment) =>
      JSX_DIRECTIVE.test(comment.value) || (comment.type === "Line" && NO_DEFAULT_LIB.test(comment.value)));
}

function privateJsxTags(literal: ESTree.TSTypeLiteral, source: SourceCode): ESTree.JSXOpeningElement[] | undefined {
  const annotation = parentOf(literal);
  if (annotation?.type !== "TSTypeAnnotation") return undefined;
  // Direct destructuring keeps the complete props type out of the component body.
  const pattern = parentOf(annotation);
  if (pattern?.type !== "ObjectPattern" || pattern.properties.some((property) => property.type === "RestElement")) {
    return undefined;
  }
  // A whole-parameter initializer can make TypeScript infer the complete props type.
  const declaration = parentOf(pattern);
  if (
    declaration?.type !== "FunctionDeclaration" || declaration.id === null || declaration.typeParameters != null ||
    parentOf(declaration)?.type !== "Program"
  ) {
    return undefined;
  }
  const name = declaration.id.name;
  const binding = source.getDeclaredVariables(declaration).find((variable) => variable.name === name);
  if (binding?.defs.length !== 1) return undefined;
  const tags: ESTree.JSXOpeningElement[] = [];
  for (const { identifier } of binding.references) {
    const tag = parentOf(identifier);
    if (
      (tag?.type !== "JSXOpeningElement" && tag?.type !== "JSXClosingElement") ||
      tag.name.type !== "JSXIdentifier" ||
      tag.name.range[0] !== identifier.range[0]
    ) return undefined;
    if (tag.type === "JSXClosingElement") continue;
    if (exposesContextualProps(tag)) return undefined;
    tags.push(tag);
  }
  return tags.length > 0 ? tags : undefined;
}

function exposesContextualProps(tag: ESTree.JSXOpeningElement): boolean {
  if (tag.attributes.some((attribute) => attribute.type === "JSXSpreadAttribute")) return true;
  // A yield under a JSX attribute can expose its contextual type in a generator signature.
  for (let caller = parentOf(tag); caller !== null; caller = parentOf(caller)) {
    if ((caller.type === "FunctionDeclaration" || caller.type === "FunctionExpression") && caller.generator) return true;
  }
  return false;
}

function jsxPreservesProps(native: NativeTypes, tags: readonly ESTree.JSXOpeningElement[]): boolean {
  const { ast, checker, program, sync } = native;
  const { jsx, jsxFactory, jsxImportSource, reactNamespace } = program.getCompilerOptions();
  // Classic and preserved JSX select React.JSX or the global JSX namespace.
  if (
    jsxFactory || jsxImportSource || reactNamespace || jsx === sync.JsxEmit.ReactJSX || jsx === sync.JsxEmit.ReactJSXDev
  ) return false;
  const globalJsx = checker.resolveName("JSX", sync.SymbolFlags.Namespace);
  return tags.every((tag) => {
    const location = native.node(tag);
    if (location === undefined || (!ast.isJsxOpeningElement(location) && !ast.isJsxSelfClosingElement(location))) return false;
    const component = checker.getTypeAtLocation(location.tagName);
    if ((component.flags & (sync.TypeFlags.Any | sync.TypeFlags.Unknown | sync.TypeFlags.Never)) !== 0) return false;
    // The compiler's JSX lookup skips value-only bindings with this name.
    const react = checker.resolveName("React", sync.SymbolFlags.Namespace, location);
    const reactJsx = react === undefined ? undefined : namespaceExport(native, react, "JSX");
    return [reactJsx, globalJsx].every((namespace) => namespace === undefined || (
      intrinsicAttributesPreserveProps(native, namespace) && managedAttributesPreserveProps(native, namespace, component)
    ));
  });
}

function intrinsicAttributesPreserveProps(native: NativeTypes, namespace: TsSymbol): boolean {
  const intrinsic = namespaceExport(native, namespace, "IntrinsicAttributes");
  if (intrinsic === undefined) return true;
  const declaration = singleDeclaration(native, intrinsic);
  if (declaration === undefined || !isVerifiedReactSource(declaration.getSourceFile())) return false;

  // A custom intrinsic member can expose the intersection with the props through polymorphic `this`.
  // Check the inherited declaration as well so an augmentation of React.Attributes falls back.
  const bases = native.checker.getDeclaredTypeOfSymbol(intrinsic).getBaseTypes() ?? [];
  const base = bases[0]?.getSymbol();
  if (bases.length !== 1 || base?.name !== "Attributes") return false;
  const attributes = singleDeclaration(native, base);
  return attributes !== undefined && isVerifiedReactSource(attributes.getSourceFile());
}

function managedAttributesPreserveProps(native: NativeTypes, namespace: TsSymbol, component: Type): boolean {
  const manager = namespaceExport(native, namespace, "LibraryManagedAttributes");
  if (manager === undefined) return true;
  const { ast, checker } = native;
  const declaration = singleDeclaration(native, manager);
  if (
    declaration === undefined || !ast.isTypeAliasDeclaration(declaration) || declaration.typeParameters?.length !== 2 ||
    declaration.typeParameters.some((parameter) => parameter.constraint !== undefined || parameter.defaultType !== undefined)
  ) return false;
  const input = declaration.typeParameters[1];
  if (input !== undefined && isParameterReference(native, declaration.type, input.name.text)) return true;

  // These members select React's memo, lazy and default-props branches.
  return isVerifiedReactSource(declaration.getSourceFile()) &&
    ["type", "_result", "defaultProps"].every((name) => checker.getPropertyOfType(component, name) === undefined);
}

function isVerifiedReactSource(source: SourceFile): boolean {
  const cached = verifiedReactDeclarations.get(source);
  if (cached !== undefined) return cached;
  const verified = createHash("sha256").update(source.text, "utf8").digest("hex") === REACT_DECLARATION_SHA256;
  verifiedReactDeclarations.set(source, verified);
  return verified;
}

function resolvesStandardReadonly(native: NativeTypes, location: TsNode): boolean {
  const symbol = native.checker.resolveName("Readonly", native.sync.SymbolFlags.Type, location, false);
  if (symbol === undefined || !native.file.isDefaultLibrarySymbol(symbol)) return false;
  const declaration = singleDeclaration(native, symbol);
  return declaration !== undefined && native.ast.isTypeAliasDeclaration(declaration) &&
    declaration.getText(declaration.getSourceFile()).replace(/\s+/gu, "") ===
      "typeReadonly<T>={readonly[PinkeyofT]:T[P];};";
}

function isParameterReference(native: NativeTypes, node: TypeNode, name: string): boolean {
  return native.ast.isTypeReferenceNode(node) && native.ast.isIdentifier(node.typeName) && node.typeName.text === name &&
    !node.typeArguments?.length;
}

function namespaceExport(native: NativeTypes, symbol: TsSymbol, name: string): TsSymbol | undefined {
  return native.checker.getExportsOfModule(resolvedAlias(native, symbol)).find((item) => item.name === name);
}

function singleDeclaration(native: NativeTypes, symbol: TsSymbol) {
  const declarations = resolvedAlias(native, symbol).declarations;
  const [declaration] = declarations;
  return declaration === undefined || declarations.length !== 1 ? undefined : declarationNode(native, declaration);
}

function resolvedAlias(native: NativeTypes, symbol: TsSymbol): TsSymbol {
  return (symbol.flags & native.sync.SymbolFlags.Alias) !== 0 ? native.checker.getAliasedSymbol(symbol) : symbol;
}

function firstParamType(params: readonly ESTree.ParamPattern[]): ESTree.TSType | undefined {
  const firstParam = params[0];
  if (firstParam === undefined) return undefined;
  const target = firstParam.type === "AssignmentPattern" ? firstParam.left : firstParam;
  if (target.type === "Identifier" || target.type === "ObjectPattern") {
    return target.typeAnnotation?.typeAnnotation;
  }
  return undefined;
}

function fcPropsType(id: ESTree.BindingIdentifier): ESTree.TSType | undefined {
  const typeNode = id.typeAnnotation?.typeAnnotation;
  if (
    typeNode === undefined ||
    typeNode.type !== "TSTypeReference" ||
    !isReactTypeName(typeNode.typeName, (name) => FC_TYPE_NAMES.has(name))
  ) {
    return undefined;
  }
  return typeNode.typeArguments?.params[0];
}

function unwrapComponentInit(init: ESTree.Expression | null): UnwrappedComponent | null {
  let current: Node | null = init;
  let forwardRefPropsType: ESTree.TSType | undefined;
  while (current !== null) {
    current = unwrapExpression(current);
    if (current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression") {
      return { fn: current, forwardRefPropsType };
    }
    if (current.type !== "CallExpression") return null;
    const kind = callWrapperKind(current.callee);
    if (kind === null) return null;
    if (kind === "forwardRef" && forwardRefPropsType === undefined) {
      forwardRefPropsType = current.typeArguments?.params[1];
    }
    const firstArg = current.arguments[0];
    if (firstArg === undefined || firstArg.type === "SpreadElement") return null;
    current = firstArg;
  }
  return null;
}

function callWrapperKind(callee: Node): "memo" | "forwardRef" | null {
  const target = unwrapExpression(callee);
  if (target.type === "Identifier") {
    return target.name === "memo" || target.name === "forwardRef" ? target.name : null;
  }
  if (target.type === "MemberExpression") {
    const object = unwrapExpression(target.object);
    const property = getPropertyName(target);
    if (object.type === "Identifier" && object.name === "React" && (property === "memo" || property === "forwardRef")) {
      return property;
    }
  }
  return null;
}

function hasInspectableType(typeNode: ESTree.TSType | undefined): boolean {
  if (typeNode === undefined || isReadonlyWrapped(typeNode)) return false;
  if (typeNode.type === "TSTypeLiteral") return typeNode.members.length > 0;
  if (typeNode.type === "TSParenthesizedType") return hasInspectableType(typeNode.typeAnnotation);
  if (typeNode.type === "TSIntersectionType" || typeNode.type === "TSUnionType") {
    return typeNode.types.some(hasInspectableType);
  }
  if (typeNode.type !== "TSTypeReference") return false;
  if (isPropsWithChildren(typeNode.typeName)) {
    return hasInspectableType(typeNode.typeArguments?.params[0]);
  }
  return typeNode.typeName.type === "Identifier";
}

/** Base UI components can return an element without writing JSX, directly or via a local const. */
function returnsBaseUiElement(source: SourceCode, body: Node): boolean {
  if (!source.text.includes(BASE_UI_RENDER)) return false;
  if (body.type !== "BlockStatement") return isBaseUiElement(source, body);
  return body.body.some((statement) =>
    statement.type === "ReturnStatement" && statement.argument != null && isBaseUiElement(source, statement.argument));
}

function isBaseUiElement(source: SourceCode, expression: Node): boolean {
  let value = unwrapExpression(expression);
  if (value.type === "Identifier") {
    const local = stableConstInitializer(source, value);
    if (!local || enclosingFunction(local.declaration) !== enclosingFunction(value)) return false;
    value = unwrapExpression(local.value);
  }
  return value.type === "CallExpression" && isImportedCall(source, value, RENDER_HOOKS, RENDER_MODULES);
}

function containsJsx(node: Node | null | undefined, visitorKeys: VisitorKeys): boolean {
  if (node == null) return false;
  if (node.type === "JSXElement" || node.type === "JSXFragment") return true;
  return forEachAstChild(node, visitorKeys, (child) => containsJsx(child, visitorKeys));
}

function isReadonlyWrapped(typeNode: ESTree.TSType): boolean {
  return (
    typeNode.type === "TSTypeReference" &&
    typeNode.typeName.type === "Identifier" &&
    typeNode.typeName.name === "Readonly"
  );
}

function isPropsWithChildren(typeName: ESTree.TSTypeName): boolean {
  return isReactTypeName(typeName, (name) => name === "PropsWithChildren");
}

function isReactTypeName(typeName: ESTree.TSTypeName, matches: (name: string) => boolean): boolean {
  if (typeName.type === "Identifier") return matches(typeName.name);
  return (
    typeName.type === "TSQualifiedName" &&
    typeName.left.type === "Identifier" &&
    typeName.left.name === "React" &&
    matches(typeName.right.name)
  );
}
