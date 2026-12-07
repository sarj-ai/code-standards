import rule from "../../src/rules/store-method-repeats-entity.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "repeated" } as const;

ruleTester().run("store-method-repeats-entity", rule, {
  valid: [
    "interface InvoiceLineStore { listForInvoice(id: string): void }",
    "interface InvoiceLineStore { listRefundsForLine(id: string): void }",
    "interface UserStore { setUser(id: string): void; hasUser(id: string): boolean }",
    "class UserStore extends ExternalStore { getUser(id: string) {} }",
    "interface UserStore { get(id: string): void; getUser(id: string): void }",
    "interface UserService { getUser(id: string): void }",
    { filename: "service.test.ts", code: "interface InvoiceLineStore { listLinesForInvoice(id: string): void }" },
  ],
  invalid: [
    { code: "interface InvoiceLineStore { listLinesForInvoice(id: string): void }", errors: [ERROR] },
    { code: "class DatabaseUserRepository { getUser(id: string) {} }", errors: [ERROR] },
    { code: "interface CompanyStore { getCompanies(): void }", errors: [ERROR] },
    { code: "class HumanReviewStore { readReview(id: string) {} }", errors: [ERROR] },
  ],
});
