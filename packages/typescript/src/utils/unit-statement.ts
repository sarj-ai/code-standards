/** @fileoverview unit-statement — Find out whether a comment or a string beside a declaration says the unit of its number. */

import type { Node, SourceCode } from "../types.js";
import { enclosingFunction } from "./stable-value-binding.js";

const COMMENT_LINE = /^\s*(?:\/\/|\/?\*)/u;
/** What may stand between a comment and the declaration it describes: more comment, or another constant of the group. */
const SAME_GROUP = /^\s*(?:\/\/|\/?\*|(?:export )?const \w+ = .*;$)/u;
const TYPE_MEMBER = /^\s*(?:readonly )?([\w$]+)\??: number\b/u;

/** Where the comments of a file state a unit. */
interface StatedUnits {
  /** Lines with such a comment, and the lines it describes. */
  readonly lines: ReadonlySet<number>;
  /** Members of types on those lines. */
  readonly members: ReadonlySet<string>;
  /** The comments themselves, by their last line. */
  readonly comments: ReadonlyMap<number, string>;
}

/** Make the check for the units that `pattern` matches. It tells whether the declaration `owner` of `name` states one. */
export function unitStatement(pattern: RegExp): (owner: Node, name: string, source: SourceCode) => boolean {
  /** By syntax tree, because Oxlint reuses one SourceCode for every file. */
  const files = new WeakMap<Node, StatedUnits>();
  return (owner, name, source) => {
    let stated = files.get(source.ast);
    if (stated === undefined) {
      stated = readStatedUnits(source, pattern);
      files.set(source.ast, stated);
    }
    if (stated.members.has(name)) return true;
    for (let row = owner.loc.start.line; row <= owner.loc.end.line; row++) if (stated.lines.has(row)) return true;
    if (source.getTokens(owner).some(({ type, value }) => (type === "String" || type === "Template") && pattern.test(value))) return true;
    const signature = enclosingFunction(owner);
    const documentation = signature === null ? undefined : stated.comments.get(signature.loc.start.line - 1);
    return documentation?.split("@param").slice(1).some((text) => text.split(/[^\w$]+/u).includes(name)) ?? false;
  };
}

function readStatedUnits(source: SourceCode, pattern: RegExp): StatedUnits {
  const stating = source.getAllComments().filter(({ value }) => pattern.test(value));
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
