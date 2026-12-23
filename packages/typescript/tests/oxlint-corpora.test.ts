import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, beforeEach, expect, test, vi } from "vitest";

let checkouts: string;

beforeEach(async () => {
  checkouts = await mkdtemp(join(tmpdir(), "sarj-corpora-"));
  vi.resetModules();
  vi.stubEnv("SARJ_REPOS", checkouts);
});

afterEach(async () => {
  vi.unstubAllEnvs();
  await rm(checkouts, { recursive: true, force: true });
});

test("refuses to compare rules when no checkout is found", async () => {
  const { selectCorpora } = await import("../scripts/oxlint/lib.ts");

  await expect(selectCorpora(undefined)).rejects.toThrow(`No checkout to lint in ${checkouts}`);
});

test("refuses a corpus filter that matches no checkout", async () => {
  await mkdir(join(checkouts, "banking"));
  const { selectCorpora } = await import("../scripts/oxlint/lib.ts");

  await expect(selectCorpora("bankng")).rejects.toThrow("No checkout to lint");
});

test("refuses to leave out a corpus that was asked for", async () => {
  await mkdir(join(checkouts, "banking"));
  const { selectCorpora } = await import("../scripts/oxlint/lib.ts");

  await expect(selectCorpora("banking,platform,wikki")).rejects.toThrow(
    `No checkout to lint for platform, wikki in ${checkouts}`,
  );
});

test("keeps the checkouts that exist", async () => {
  await mkdir(join(checkouts, "banking"));
  const { selectCorpora } = await import("../scripts/oxlint/lib.ts");

  await expect(selectCorpora(undefined)).resolves.toEqual([
    { name: "banking", cwd: join(checkouts, "banking") },
  ]);
});
