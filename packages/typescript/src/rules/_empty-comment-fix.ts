/**
 * @fileoverview _empty-comment-fix — remove an isolated empty comment without touching its neighbours.
 */

import { LINE_TERMINATOR } from "../utils/syntax-kinds.js";
import type { Comment, Fix } from "@oxlint/plugins";

const HORIZONTAL_WHITESPACE = /[^\S\r\n\u2028\u2029]/u;

export function emptyCommentFix(
  text: string,
  comment: Comment,
  previous: Comment | undefined,
  next: Comment | undefined,
): Fix | null {
  if (comment.type === "Shebang" || comment.value.trim() !== "" || LINE_TERMINATOR.test(comment.value)) return null;

  const line = comment.loc.start.line;
  // Keep contiguous comment runs and avoid changing a neighboring tool comment's context.
  if ((previous !== undefined && previous.loc.end.line >= line - 1) ||
    (next !== undefined && next.loc.start.line <= line + 1)) return null;

  const [start, end] = comment.range;
  const fileStart = text.startsWith("\uFEFF") ? 1 : 0;
  let paddingStart = start;
  while (paddingStart > fileStart && HORIZONTAL_WHITESPACE.test(text.charAt(paddingStart - 1))) paddingStart--;
  let paddingEnd = end;
  while (HORIZONTAL_WHITESPACE.test(text.charAt(paddingEnd))) paddingEnd++;
  const startsLine = paddingStart === fileStart || LINE_TERMINATOR.test(text.charAt(paddingStart - 1));
  const endsLine = paddingEnd === text.length || LINE_TERMINATOR.test(text.charAt(paddingEnd));
  if (endsLine) {
    // An empty line must not fuse a preceding bare CR with a following LF.
    if (startsLine && text.charAt(paddingStart - 1) === "\r" && text.charAt(paddingEnd) === "\n") return null;
    return { range: [paddingStart, paddingEnd], text: "" };
  }
  return { range: [start, end], text: " " };
}
