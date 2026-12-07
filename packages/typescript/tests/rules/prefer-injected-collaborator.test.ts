import rule from "../../src/rules/prefer-injected-collaborator.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "inject" } as const;

ruleTester().run("prefer-injected-collaborator", rule, {
  valid: [
    "interface Billing { run(): void } class Job { #billing: Billing; constructor(billing: Billing) { this.#billing = billing; } run() { this.#billing.run(); } }",
    "import { BillingService } from './billing.js'; class Job extends FrameworkJob { #billing; constructor(repo: Repo) { super(); this.#billing = new BillingService(repo); } run() { this.#billing.run(); } }",
    "import { BillingService } from 'vendor'; class Job { #billing; constructor(repo: Repo) { this.#billing = new BillingService(repo); } run() { this.#billing.run(); } }",
    "import { BillingService } from './billing.js'; class Job { #billing; constructor(repo: Repo) { this.#billing = new BillingService(repo, 'local'); } run() { this.#billing.run(); } }",
    "class Job { #items; constructor(items: Iterable<Item>) { this.#items = new Set(items); } run() { this.#items.clear(); } }",
    "import { BillingService } from './billing.js'; class Job { #billing; constructor(repo: Repo) { this.#billing = new BillingService(repo); } }",
    { filename: "service.test.ts", code: "import { BillingService } from './billing.js'; class Job { #billing: BillingService; constructor(repo: Repo) { this.#billing = new BillingService(repo); } run() { this.#billing.run(); } }" },
  ],
  invalid: [
    { code: "import { BillingService } from './billing.js'; class Job { #billing: BillingService; constructor(repo: Repo) { this.#billing = new BillingService(repo); } run() { this.#billing.run(); } }", errors: [ERROR] },
    { code: "import { BillingService as Billing } from '@sarj-ai/shared/billing'; class Job { #billing: Billing; constructor(dependencies: Dependencies) { this.#billing = new Billing(dependencies.repo); } run() { this.#billing.run(); } }", errors: [ERROR] },
    { code: "import { BillingClient } from './billing.js'; class Job { #billing: BillingClient; constructor(repo: Repo, billing?: BillingClient) { this.#billing = billing ?? new BillingClient(repo); } run() { this.#billing.run(); } }", errors: [ERROR] },
  ],
});
