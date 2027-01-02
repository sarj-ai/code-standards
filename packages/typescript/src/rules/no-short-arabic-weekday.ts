/**
 * @fileoverview no-short-arabic-weekday — do not format Arabic weekdays with `weekday: "short"`.
 *
 * Chromium and Node.js print the full Arabic weekday with its definite article for `weekday: "short"`, matching
 * `weekday: "long"`, whereas Safari and iOS drop the definite article. Use `weekday: "long"` for Arabic locales.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression, variablesIn } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName, isIntl, neverFormats } from "../utils/intl.js";
import { constantValue, isNarrowedBefore, LOCALE_METHODS, localeMatchesPattern } from "../utils/locale-match.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-short-arabic-weekday";
const WEEKDAY_FORMAT_TEXT = /\bDateTimeFormat\b|\.\s*toLocale(?:Date|Time)?String\b|\[\s*["'`]toLocale/u;
const ARABIC_LOCALE = /^ar(?![a-z\d])/iu;
const OBJECT: ReadonlySet<string> = new Set(["Object"]);
const MAX_DEPTH = 8;

type Format = ESTree.CallExpression | ESTree.NewExpression;
type WeekdayVerdict = "short" | "other" | "missing";

interface WeekdayCheckContext {
  readonly source: SourceCode;
  readonly callSite: Node;
  readonly localeVars: ReadonlySet<TsVariable>;
  readonly seen: Set<Node>;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Use `weekday: \"long\"` instead of `weekday: \"short\"` when formatting dates in Arabic.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      shortArabicWeekday:
        "`{{name}}` with `weekday: \"short\"` and an Arabic locale drops the definite article on Safari and iOS. Use `weekday: \"long\"` for Arabic (for example, `weekday: lang === \"ar\" ? \"long\" : \"short\"` or separate formatters per locale).",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    let calls: { readonly node: ESTree.CallExpression; readonly name: string }[] = [];
    const ownMethods = new Set<string>();

    function checkFormatter(node: Format): void {
      const callee = unwrapExpression(node.callee);
      if (callee.type !== "MemberExpression" || !isIntl(source, callee.object) || getPropertyName(callee) !== "DateTimeFormat") return;
      if (!neverFormats(source, node) && usesShortArabicWeekday(source, node)) {
        context.report({ node, messageId: "shortArabicWeekday", data: { name: "Intl.DateTimeFormat" } });
      }
    }

    function recordOwnMethod(node: Node): void {
      const name = getPropertyName(node);
      if (name !== null) ownMethods.add(name);
    }

    return {
      before() {
        source = context.sourceCode;
        calls = [];
        ownMethods.clear();
        if (!source.text.includes("weekday") || !WEEKDAY_FORMAT_TEXT.test(source.text)) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isStoryFile(file) && !isScriptFile(file) && !isGeneratedFile(file, source.text);
      },
      MethodDefinition: recordOwnMethod,
      PropertyDefinition: recordOwnMethod,
      Property(node) {
        if (parentOf(node)?.type === "ObjectExpression") recordOwnMethod(node);
      },
      NewExpression: checkFormatter,
      CallExpression(node) {
        checkFormatter(node);
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const name = getPropertyName(callee);
        if (name !== null && LOCALE_METHODS.has(name) && usesShortArabicWeekday(source, node)) {
          calls.push({ node, name });
        }
      },
      "Program:exit"() {
        for (const { node, name } of calls) {
          if (!ownMethods.has(name)) context.report({ node, messageId: "shortArabicWeekday", data: { name } });
        }
      },
    };
  },
});

function usesShortArabicWeekday(source: SourceCode, node: Format): boolean {
  const [locale, options] = node.arguments;
  if (locale === undefined || options === undefined || locale.type === "SpreadElement" || options.type === "SpreadElement" ||
    !localeMatchesPattern(source, locale, node, ARABIC_LOCALE, { followHelpers: true })) {
    return false;
  }
  const checkCtx: WeekdayCheckContext = {
    source,
    callSite: node,
    localeVars: collectReferencedVariables(source, locale),
    seen: new Set(),
  };
  return optionsCanHaveShortWeekday(checkCtx, options);
}

function optionsCanHaveShortWeekday(ctx: WeekdayCheckContext, options: Node): boolean {
  const raw = unwrapExpression(options);
  if (isBindingNarrowed(ctx.source, raw, ctx.callSite)) return false;
  const resolved = resolveImmutableValue(ctx.source, raw, ctx.callSite);
  if (resolved === null || ctx.seen.has(resolved)) return false;
  ctx.seen.add(resolved);
  try {
    if (resolved.type === "ObjectExpression") {
      return objectWeekdayVerdict(ctx, resolved) === "short";
    }
    if (resolved.type === "ConditionalExpression") {
      return branchPairHasShortWeekday(ctx, resolved.test, resolved.consequent, resolved.alternate);
    }
    if (resolved.type === "LogicalExpression") {
      if (resolved.operator === "&&") {
        return !conditionCorrelatesOrNarrows(ctx, resolved.left) && optionsCanHaveShortWeekday(ctx, resolved.right);
      }
      return branchPairHasShortWeekday(ctx, resolved.left, resolved.left, resolved.right);
    }
    return false;
  } finally {
    ctx.seen.delete(resolved);
  }
}

function resolveImmutableValue(source: SourceCode, node: Node, callSite: Node): Node | null {
  let value = unwrapExpression(node);
  for (let depth = 0; depth < MAX_DEPTH; depth += 1) {
    if (value.type === "Identifier") {
      const variable = findVariable(source.getScope(value), value.name);
      if (variable !== null && optionsVariableMutated(source, variable, new Set(), callSite)) return null;
      const initial = stableConstInitializer(source, value);
      if (initial === null) return value;
      value = unwrapExpression(initial.value);
      continue;
    }
    const frozen = unwrappedObjectFreezeArg(source, value);
    if (frozen !== null) {
      value = frozen;
      continue;
    }
    return value;
  }
  return value;
}

function optionsVariableMutated(source: SourceCode, variable: TsVariable, seen: Set<TsVariable>, callSite: Node): boolean {
  if (seen.has(variable)) return false;
  seen.add(variable);
  return variable.references.some((reference) =>
    reference.init !== true && referenceMutatesOptions(source, outerExpression(reference.identifier), seen, callSite));
}

function referenceMutatesOptions(source: SourceCode, use: Node, seen: Set<TsVariable>, callSite: Node): boolean {
  const parent = parentOf(use);
  if (parent === null) return false;
  if (parent.type === "MemberExpression" && parent.object === use) return true;
  if (parent.type === "VariableDeclarator" && parent.init === use && parent.id.type === "Identifier") {
    const aliasVar = findVariable(source.getScope(parent.id), parent.id.name);
    return aliasVar !== null && optionsVariableMutated(source, aliasVar, seen, callSite);
  }
  return parent.type === "CallExpression" && parent.arguments[0] === use && parent !== callSite;
}

function unwrappedObjectFreezeArg(source: SourceCode, node: Node): Node | null {
  if (node.type !== "CallExpression" || node.arguments.length !== 1) return null;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || !isGlobalName(source, unwrapExpression(callee.object), OBJECT) ||
    getPropertyName(callee) !== "freeze") return null;
  const [arg] = node.arguments;
  return arg !== undefined && arg.type !== "SpreadElement" ? unwrapExpression(arg) : null;
}

function branchPairHasShortWeekday(ctx: WeekdayCheckContext, condition: Node, first: Node, second: Node): boolean {
  const firstShort = optionsCanHaveShortWeekday(ctx, first);
  const secondShort = optionsCanHaveShortWeekday(ctx, second);
  if (firstShort && secondShort) return true;
  if (!firstShort && !secondShort) return false;
  return !conditionCorrelatesOrNarrows(ctx, condition);
}

function objectWeekdayVerdict(ctx: WeekdayCheckContext, object: ESTree.ObjectExpression): WeekdayVerdict {
  for (let index = object.properties.length - 1; index >= 0; index -= 1) {
    const property = object.properties[index];
    if (property === undefined) continue;
    if (property.type === "Property") {
      const name = getPropertyName(property);
      if (name === null) return "other";
      if (name !== "weekday") continue;
      return weekdayValueVerdict(ctx, property.value, new Set());
    }
    const spread = resolveImmutableValue(ctx.source, property.argument, ctx.callSite);
    if (spread === null || spread.type !== "ObjectExpression" || ctx.seen.has(spread)) return "other";
    ctx.seen.add(spread);
    const verdict = objectWeekdayVerdict(ctx, spread);
    ctx.seen.delete(spread);
    if (verdict !== "missing") return verdict;
  }
  return "missing";
}

function weekdayValueVerdict(ctx: WeekdayCheckContext, expr: Node, seen: Set<Node>): "short" | "other" {
  const raw = unwrapExpression(expr);
  if (isBindingNarrowed(ctx.source, raw, ctx.callSite)) return "other";
  const val = constantValue(ctx.source, raw);
  if (seen.has(val)) return "other";
  if (staticString(val) === "short") return "short";
  if (val.type !== "ConditionalExpression") return "other";
  seen.add(val);
  try {
    const consequent = weekdayValueVerdict(ctx, val.consequent, seen) === "short";
    const alternate = weekdayValueVerdict(ctx, val.alternate, seen) === "short";
    if (consequent && alternate) return "short";
    if (!consequent && !alternate) return "other";
    return conditionCorrelatesOrNarrows(ctx, val.test) ? "other" : "short";
  } finally {
    seen.delete(val);
  }
}

function conditionCorrelatesOrNarrows(ctx: WeekdayCheckContext, condition: Node): boolean {
  const vars = collectReferencedVariables(ctx.source, condition);
  for (const variable of vars) {
    if (ctx.localeVars.has(variable) || isNarrowedBefore(ctx.callSite, variable)) return true;
  }
  return false;
}

function isBindingNarrowed(source: SourceCode, node: Node, callSite: Node): boolean {
  if (node.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(node), node.name);
  return variable !== null && isNarrowedBefore(callSite, variable);
}

function collectReferencedVariables(source: SourceCode, node: Node): Set<TsVariable> {
  const vars = new Set<TsVariable>();
  const expanded = new Set<TsVariable>();
  expandVariables(source, node, vars, expanded);
  return vars;
}

function expandVariables(source: SourceCode, node: Node, vars: Set<TsVariable>, expanded: Set<TsVariable>): void {
  for (const ident of variablesIn(node, source)) {
    const variable = findVariable(source.getScope(ident), ident.name);
    if (variable === null) continue;
    vars.add(variable);
    if (expanded.has(variable)) continue;
    expanded.add(variable);
    const init = stableVariableInitializer(variable);
    if (init !== null) expandVariables(source, init, vars, expanded);
  }
}

function stableVariableInitializer(variable: TsVariable): Node | null {
  if (variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const [definition] = variable.defs;
  if (definition?.type === "FunctionName") return definition.node;
  if (definition?.type === "Variable" && definition.node.type === "VariableDeclarator" && definition.node.id.type === "Identifier") {
    return definition.node.init;
  }
  return null;
}
