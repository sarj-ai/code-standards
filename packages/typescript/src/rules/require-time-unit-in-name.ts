/**
 * @fileoverview require-time-unit-in-name — Put the unit in the name of a numeric time span.
 *
 * The TypeScript twin of the unnamed constants in the Python rule `prefer-semantic-temporal-types`.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, tsReference, type TsReference } from "../types.js";
import { isErasedExpression, isWrittenOrDeleted, outerExpression, parentOf } from "../utils/ast.js";
import { splitIdentifier } from "../utils/comments.js";
import { docsUrl } from "../utils/docs-url.js";
import { isWireProperty } from "../utils/is-wire-property.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { getPropertyName, staticPropertyName } from "../utils/static-string.js";
import { zodFactory, zodNumberKeys } from "./_zod-schema.js";

const NAME = "require-time-unit-in-name";
const TIMERS: ReadonlySet<string> = new Set(["setTimeout", "setInterval"]);
const GLOBAL_OBJECTS: ReadonlySet<string> = new Set(["globalThis", "global", "window", "self"]);
// Oxlint reuses its SourceCode object across files.
const WRITTEN_GLOBAL_TIMERS = new WeakMap<ESTree.Program, ReadonlySet<string>>();

const SPANS: ReadonlySet<string> = new Set([
  "backoff", "cooldown", "deadline", "debounce", "delay", "duration", "grace", "throttle", "timeout", "ttl",
]);
/** What happens once per interval, when it is no axis, page or turn. */
const REPEATED: ReadonlySet<string> = new Set([
  "check", "debounce", "dedupe", "deduping", "heartbeat", "ping", "poll", "polling", "refetch", "refresh", "retry", "sample",
]);
const OTHER_MEANING: ReadonlySet<string> = new Set([
  // The unit is there.
  "s", "sec", "secs", "second", "seconds", "ms", "micros", "millis", "millisecond", "milliseconds", "us", "usec", "microsecond",
  "microseconds", "ns", "nanos", "nanosecond", "nanoseconds", "mins", "minute", "minutes", "h", "hr", "hrs", "hour", "hours",
  "day", "days", "week", "weeks", "month", "months", "year", "years",
  // A count.
  "attempts", "beats", "blocks", "factor", "fraction", "frame", "frames", "hops", "multicast", "multiplier", "per",
  "ratio", "retries", "samples", "share", "steps", "tick", "ticks", "tokens", "turns",
  // An exit code or a status.
  "code", "err", "error", "exit", "status",
]);
const TIMEOUT_STATUSES: ReadonlySet<number> = new Set([408, 504]);
/** Exports that Next.js and React Router look up by name. */
const FRAMEWORK_EXPORTS: ReadonlySet<string> = new Set(["maxDuration", "streamTimeout"]);
const STATED_UNIT =
  /\d\s?[smh]\b|\(s\)|(?:\b|\d)(?:m?secs?|seconds?|ms|[uµμ]s|(?:milli|micro|nano)s(?:econds?)?|mins?|minutes?|hrs?|hours?|days?|weeks?|months?|years?|beats|frames|hops|steps|ticks|factor|multiplier)\b/iu;
const COMMENT_LINE = /^\s*(?:\/\/|\/?\*)/u;
/** What may stand between a comment and the declaration it describes: more comment, or another constant of the group. */
const SAME_GROUP = /^\s*(?:\/\/|\/?\*|(?:export )?const \w+ = .*;$)/u;
const TYPE_MEMBER = /^\s*(?:readonly )?([\w$]+)\??: number\b/u;
const SNAKE_CASE = /[a-z\d]_[a-z\d]/u;

function hidesUnit(name: string): boolean {
  const words = splitIdentifier(name);
  const last = words.at(-1) ?? "";
  return (SPANS.has(last) || last === "interval" && REPEATED.has(words.at(-2) ?? "")) &&
    !words.some((word) => OTHER_MEANING.has(word));
}

/** A type such as `Milliseconds` would say the unit. */
function isPlainNumberType(type: Node | null | undefined): boolean {
  return type == null || type.type === "TSNumberKeyword" ||
    type.type === "TSTypeReference" && type.typeName.type === "Identifier" && type.typeName.name === "const";
}

function isPositiveNumber(input: Node | null): boolean {
  let value = input;
  while (value !== null && isErasedExpression(value)) {
    if ("typeAnnotation" in value && !isPlainNumberType(value.typeAnnotation)) return false;
    value = value.expression;
  }
  return value?.type === "Literal" && typeof value.value === "number" && value.value > 0 &&
    !TIMEOUT_STATUSES.has(value.value);
}

/** A plain number under a name that hides its unit. */
function isUnitless({ name, typeAnnotation }: ESTree.BindingIdentifier): boolean {
  return hidesUnit(name) && isPlainNumberType(typeAnnotation?.typeAnnotation);
}

/** Where the comments of a file state a unit. */
interface StatedUnits {
  /** Lines with such a comment, and the lines it describes. */
  readonly lines: ReadonlySet<number>;
  /** Members of types on those lines. */
  readonly members: ReadonlySet<string>;
  /** The comments themselves, by their last line. */
  readonly comments: ReadonlyMap<number, string>;
}

/** Whether a string or comment in the declaration, or a comment attached to it, says the unit. */
function statesUnit(owner: Node, name: string, source: SourceCode): boolean {
  const stated = statedUnits(source);
  if (stated.members.has(name)) return true;
  for (let row = owner.loc.start.line; row <= owner.loc.end.line; row++) if (stated.lines.has(row)) return true;
  if (source.getTokens(owner).some(({ type, value }) => (type === "String" || type === "Template") && STATED_UNIT.test(value))) return true;
  const signature = enclosingFunction(owner);
  const documentation = signature === null ? undefined : stated.comments.get(signature.loc.start.line - 1);
  return documentation?.split("@param").slice(1).some((text) => text.split(/[^\w$]+/u).includes(name)) ?? false;
}

/** By syntax tree, because Oxlint reuses one SourceCode for every file. */
const STATED_UNITS = new WeakMap<Node, StatedUnits>();

function statedUnits(source: SourceCode): StatedUnits {
  let stated = STATED_UNITS.get(source.ast);
  if (stated === undefined) {
    stated = readStatedUnits(source);
    STATED_UNITS.set(source.ast, stated);
  }
  return stated;
}

function readStatedUnits(source: SourceCode): StatedUnits {
  const stating = source.getAllComments().filter(({ value }) => STATED_UNIT.test(value));
  const lines = new Set<number>();
  for (const { loc: { start, end } } of stating) {
    if (COMMENT_LINE.test(source.lines[start.line - 1] ?? "")) {
      // A line that is in the set already led an earlier comment through the rest of this group.
      for (let row = end.line + 1; !lines.has(row); row++) {
        lines.add(row);
        if (!SAME_GROUP.test(source.lines[row - 1] ?? "")) break;
      }
    }
    lines.add(start.line);
  }
  const members = [...lines].flatMap((row) => TYPE_MEMBER.exec(source.lines[row - 1] ?? "")?.[1] ?? []);
  return { lines, members: new Set(members), comments: new Map(stating.map(({ value, loc }) => [loc.end.line, value])) };
}

function isFrameworkExport(name: string, declarator: Node): boolean {
  const declaration = parentOf(declarator);
  return FRAMEWORK_EXPORTS.has(name) && declaration !== null && parentOf(declaration)?.type === "ExportNamedDeclaration";
}

/** Whether somebody else names the keys: the object is loose, or a key is in snake_case. */
function isForeignShape(call: ESTree.CallExpression, shape: Node | null, source: SourceCode): boolean {
  return zodFactory(call.callee, source) === "looseObject" || shape?.type === "ObjectExpression" &&
    shape.properties.some((field) => field.type === "Property" && SNAKE_CASE.test(getPropertyName(field) ?? ""));
}

/** The parameter that a native timer reads directly as its delay in milliseconds. */
function timerDelayParameter(call: ESTree.CallExpression, source: SourceCode): Identifier | null {
  const { callee } = call;
  const [callback, delay] = call.arguments;
  if (call.optional || callee.type !== "Identifier" || !TIMERS.has(callee.name) ||
    callback?.type === "SpreadElement" || delay?.type !== "Identifier" ||
    (delay.name !== "interval" && !hidesUnit(delay.name))) return null;

  const timer = valueReference(source, callee)?.resolved;
  if (timer === undefined) return null;
  if (timer === null) {
    const unresolved = source.scopeManager.globalScope?.through ?? [];
    if (unresolved.some((reference) => reference.identifier.name === callee.name && reference.isWrite())) return null;
  } else if (timer.defs.length !== 0 || !stableValueBinding(timer)) {
    return null;
  }

  const binding = valueReference(source, delay)?.resolved;
  const definition = binding?.defs[0];
  if (binding?.defs.length !== 1 || definition?.type !== "Parameter") return null;

  const parameter = definition.name;
  // Defaults and destructuring have an intervening pattern node.
  return parameter.type === "Identifier" && parentOf(parameter) === definition.node &&
    parameter.typeAnnotation?.typeAnnotation.type === "TSNumberKeyword" && stableValueBinding(binding) &&
    !writtenGlobalTimers(source).has(callee.name) ? parameter : null;
}

function valueReference(source: SourceCode, identifier: Identifier): TsReference | undefined {
  const reference = source.getScope(identifier).references.find((candidate) => candidate.identifier === identifier);
  return reference === undefined ? undefined : tsReference(reference);
}

/** A write through a global object can replace the timer read by a bare call. */
function writtenGlobalTimers(source: SourceCode): ReadonlySet<string> {
  const cached = WRITTEN_GLOBAL_TIMERS.get(source.ast);
  if (cached !== undefined) return cached;
  const timers = new Set<string>();
  for (const scope of source.scopeManager.scopes) {
    for (const entry of scope.references) {
      const { identifier, isValueReference, resolved } = tsReference(entry);
      if (!GLOBAL_OBJECTS.has(identifier.name) || isValueReference === false || (resolved?.defs.length ?? 0) > 0) continue;
      const receiver = outerExpression(identifier);
      const member = parentOf(receiver);
      if (member?.type !== "MemberExpression" || member.object !== receiver || !isWrittenOrDeleted(member)) continue;
      const name = staticPropertyName(member, source);
      if (name !== null && TIMERS.has(name)) timers.add(name);
    }
  }
  WRITTEN_GLOBAL_TIMERS.set(source.ast, timers);
  return timers;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Put the unit in the name of a numeric time span.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      nameUnit: "`{{name}}` does not say its unit. Put the unit in the name: `{{example}}` if the number is in milliseconds.",
      nameDefaultUnit: "`{{name}}` does not say its unit. Put the unit in the name: `{{example}}` if the number is in milliseconds. If callers or a library choose the property name, rename only the variable: `{ {{name}}: {{example}} = … }`.",
      nameKeyUnit: "`{{name}}` does not say its unit. For a control such as a timeout, count in milliseconds and name it `{{example}}`; for another time span, put its unit in the name. If other programs already use this key, keep it and state the unit in `.describe()`.",
    },
  },
  createOnce(context) {
    const checkedTimerParameters = new WeakSet<Identifier>();

    function check(node: Identifier, owner: Node, messageId: "nameDefaultUnit" | "nameKeyUnit" | "nameUnit"): void {
      const { name } = node;
      if (statesUnit(owner, name, context.sourceCode)) return;
      const example = name === name.toUpperCase() ? `${name}_MS` : name.includes("_") ? `${name}_ms` : `${name}Ms`;
      context.report({ node, messageId, data: { name, example } });
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return isGeneratedFile(file, context.sourceCode.text) || isTestFile(file, ["fixtureTree"]) ? false : undefined;
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const { id, init } = node;
        if (id.type === "Identifier" && isUnitless(id) && isPositiveNumber(init) && !isFrameworkExport(id.name, node)) {
          check(id, node, "nameUnit");
        }
      },
      AssignmentPattern(node: ESTree.AssignmentPattern): void {
        const { left, right } = node;
        if (left.type !== "Identifier" || !isUnitless(left) || !isPositiveNumber(right)) return;
        const property = parentOf(node);
        const isShorthand = property?.type === "Property" && property.shorthand;
        if (isShorthand && isWireProperty(context.sourceCode, property.key)) return;
        check(left, node, isShorthand ? "nameDefaultUnit" : "nameUnit");
      },
      CallExpression(node: ESTree.CallExpression): void {
        const parameter = timerDelayParameter(node, context.sourceCode);
        if (parameter !== null && !checkedTimerParameters.has(parameter)) {
          checkedTimerParameters.add(parameter);
          check(parameter, parameter, "nameUnit");
        }
        let isForeign: boolean | undefined;
        for (const key of zodNumberKeys(node, context.sourceCode)) {
          if (!hidesUnit(key.name)) continue;
          isForeign ??= isForeignShape(node, parentOf(key.parent), context.sourceCode);
          // Environment variables are ours, also beside one such as `no_proxy`.
          if (!isForeign || key.name === key.name.toUpperCase()) check(key, key.parent, "nameKeyUnit");
        }
      },
    };
  },
});
