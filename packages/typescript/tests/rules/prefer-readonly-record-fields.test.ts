import rule from "../../src/rules/prefer-readonly-record-fields.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "readonlyField" } as const;

ruleTester().run("prefer-readonly-record-fields", rule, {
  valid: [
    "export {}; type Span = { start: number }; const span: Span = { start: 0 }; span.start++;",
    "export {}; type Span = { start: number }; const span: Span = { start: 0 }; Object.assign(span, { start: 1 }); console.log(span.start);",
    "export {}; type Span = { start: number }; const span: Span = { start: 0 }; type Shape = typeof span; console.log(span.start);",
    "export type Span = { start: number }; const span: Span = { start: 0 }; console.log(span.start);",
    "type Span = { start: number }; export const span: Span = { start: 0 }; console.log(span.start);",
    "export {}; type Span = { start: number; toJSON: () => number }; const span: Span = { start: 0, toJSON: function () { this.start++; return this.start; } }; JSON.stringify(span);",
    "export {}; type Span = { start: number; end: number }; const span: Span = { start: 0, get end() { this.start++; return 1; } }; console.log(span.end);",
    "export {}; type Span = { start: number; advance: () => void }; const span: Span = { start: 0, advance() { span.start++; } }; span.advance();",
  ],
  invalid: [{
    code: "export {}; type Span = { start: number; readonly end: number }; const span: Span = { start: 0, end: 1 }; console.log(span.end - span.start);",
    output: "export {}; type Span = { readonly start: number; readonly end: number }; const span: Span = { start: 0, end: 1 }; console.log(span.end - span.start);",
    errors: [error],
  }],
});
