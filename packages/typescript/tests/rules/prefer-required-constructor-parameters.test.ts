import rule from "../../src/rules/prefer-required-constructor-parameters.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "required" } as const;

ruleTester().run("prefer-required-constructor-parameters", rule, {
  valid: [
    "class Service { constructor(readonly name: string | null) {} }",
    "class AppError extends Error { constructor(message = 'failed') { super(message); } }",
    "class AppError extends TypeError {} class InvalidInput extends AppError { constructor(options?: ErrorOptions) { super('invalid', options); } }",
    "class Service { constructor(value: string); constructor(value = 'default') {} }",
    "class Service { run(name = '') {} }",
    "class Failure extends globalThis.Error { constructor(message = 'failed') { super(message); } }",
    { filename: "service.cjs", code: "class Service { constructor(value = 'default') {} }" },
    { filename: "service.test.ts", code: "class Service { readonly #name: string; constructor(name = 'default') { this.#name = name; } }" },
  ],
  invalid: [
    { code: "class Service { readonly #name: string; constructor(name = 'default') { this.#name = name; } }", errors: [ERROR] },
    { code: "class Service { constructor(name?: string) {} }", errors: [ERROR] },
    { code: "class Service { constructor({ label } = { label: 'default' }) {} }", errors: [ERROR] },
    { code: "class Service { constructor(public name = '') {} }", errors: [ERROR] },
    { code: "class Parent {} class Service extends Parent { constructor(name?: string) { super(); } }", errors: [ERROR] },
  ],
});
