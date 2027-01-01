import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test, { type TestContext } from 'node:test';
import { pathToFileURL } from 'node:url';

import { ruleIntroductions } from '../src/lib/rule-introductions.ts';

async function history(t: TestContext) {
  const root = await mkdtemp(join(tmpdir(), 'rule-introduction-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const git = (...args: string[]) => execFileSync('git', args, {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_SYSTEM: '/dev/null' },
  }).trim();
  git('init', '--initial-branch=main');
  const commit = (date: string) => {
    git('add', '.');
    return execFileSync('git', ['-c', 'user.name=History fixture', '-c', 'user.email=history@example.invalid', 'commit', '-m', 'Add rule'], {
      cwd: root,
      encoding: 'utf8',
      env: { ...process.env, GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_SYSTEM: '/dev/null', GIT_AUTHOR_DATE: date, GIT_COMMITTER_DATE: date },
    });
  };
  return { root, git, commit };
}

void test('introduction dates survive renames and distinguish rules sharing a source file', async (t) => {
  const { root, git, commit } = await history(t);
  await mkdir(join(root, 'rules'));
  await writeFile(join(root, 'rules/old.ts'), "export const first = 'first-rule';\n");
  commit('2025-01-02T12:00:00Z');
  const first = git('rev-parse', 'HEAD');
  git('mv', 'rules/old.ts', 'rules/current.ts');
  commit('2025-02-03T12:00:00Z');
  await writeFile(join(root, 'rules/current.ts'), "export const first = 'first-rule';\nexport const second = 'second-rule';\n");
  commit('2025-03-04T12:00:00Z');
  const dates = await ruleIntroductions(root, [
    { id: 'standalone', path: 'rules/current.ts' },
    { id: 'first', path: 'rules/current.ts', marker: 'first-rule' },
    { id: 'second', path: 'rules/current.ts', marker: 'second-rule' },
    { id: 'uncommitted', path: 'rules/current.ts', marker: 'uncommitted-rule' },
  ]);
  assert.deepEqual(dates.get('standalone'), { commit: first, introducedAt: '2025-01-02T12:00:00.000Z' });
  assert.deepEqual(dates.get('first'), dates.get('standalone'));
  assert.equal(dates.get('second')?.introducedAt, '2025-03-04T12:00:00.000Z');
  assert.equal(dates.get('uncommitted'), null);
});

void test('a path keeps its own date through two renames, and a reused name keeps its first date', async (t) => {
  const { root, git, commit } = await history(t);
  const lines = (word: string) => Array.from({ length: 20 }, (_, index) => `${word} ${String(index)}\n`).join('');
  await writeFile(join(root, 'a.ts'), lines('alpha'));
  commit('2025-01-01T12:00:00Z');
  git('mv', 'a.ts', 'c.ts');
  commit('2025-01-03T12:00:00Z');
  git('mv', 'c.ts', 'd.ts');
  commit('2025-01-04T12:00:00Z');
  await writeFile(join(root, 'b.ts'), lines('beta'));
  commit('2025-01-05T12:00:00Z');
  git('rm', '--quiet', 'b.ts');
  commit('2025-01-05T13:00:00Z');
  await writeFile(join(root, 'a.ts'), lines('gamma'));
  await writeFile(join(root, 'b.ts'), lines('delta'));
  commit('2025-01-06T12:00:00Z');
  const dates = await ruleIntroductions(root, [
    { id: 'alpha', path: 'd.ts' },
    { id: 'reused', path: 'a.ts' },
    { id: 'restored', path: 'b.ts' },
    { id: 'untracked', path: 'none.ts' },
  ]);
  assert.equal(dates.get('alpha')?.introducedAt, '2025-01-01T12:00:00.000Z');
  assert.equal(dates.get('reused')?.introducedAt, '2025-01-01T12:00:00.000Z');
  assert.equal(dates.get('restored')?.introducedAt, '2025-01-05T12:00:00.000Z');
  assert.equal(dates.get('untracked'), null);
});

void test('a merged file dates from its merge, and a file renamed over a deleted one keeps its own date', async (t) => {
  const { root, git, commit } = await history(t);
  await writeFile(join(root, 'target.ts'), 'deleted first\n');
  commit('2025-01-01T12:00:00Z');
  await writeFile(join(root, 'source.ts'), 'renamed later\n');
  commit('2025-01-02T12:00:00Z');
  git('rm', '--quiet', 'target.ts');
  commit('2025-01-03T12:00:00Z');
  git('mv', 'source.ts', 'target.ts');
  commit('2025-01-04T12:00:00Z');
  git('switch', '--quiet', '--create', 'side');
  await writeFile(join(root, 'merged.ts'), 'from a branch\n');
  commit('2025-01-05T12:00:00Z');
  git('switch', '--quiet', 'main');
  git('-c', 'user.name=History fixture', '-c', 'user.email=history@example.invalid', 'merge', '--quiet', '--no-ff', '--no-commit', 'side');
  commit('2025-01-06T12:00:00Z');
  const dates = await ruleIntroductions(root, [
    { id: 'renamed', path: 'target.ts' },
    { id: 'merged', path: 'merged.ts' },
  ]);
  assert.equal(dates.get('renamed')?.introducedAt, '2025-01-02T12:00:00.000Z');
  assert.equal(dates.get('merged')?.introducedAt, '2025-01-06T12:00:00.000Z');
});

void test('the number of rule files does not change how many Git processes run', async (t) => {
  const { root, commit } = await history(t);
  const names = Array.from({ length: 12 }, (_, index) => `rule-${String(index)}.ts`);
  for (const name of names) await writeFile(join(root, name), `${name}\n`);
  commit('2025-01-02T12:00:00Z');
  const trace = join(root, 'trace.json');
  process.env['GIT_TRACE2_EVENT'] = trace;
  t.after(() => { delete process.env['GIT_TRACE2_EVENT']; });
  const dates = await ruleIntroductions(root, names.map((path) => ({ id: path, path })));
  assert.equal([...dates.values()].filter((date) => date !== null).length, names.length);
  const started = (await readFile(trace, 'utf8')).split('\n').filter((line) => line.includes('"event":"start"'));
  assert.equal(started.length, 3);
});

void test('rules registered through imports retain the original definition date', async (t) => {
  const { root, commit } = await history(t);
  await mkdir(join(root, 'rules'));
  await writeFile(join(root, 'rules/definition.ts'), "export const ID = 'imported-rule';\n");
  commit('2025-01-02T12:00:00Z');
  await writeFile(join(root, 'rules/registry.ts'), "import { ID } from './definition';\nexport const rules = [ID];\n");
  commit('2025-03-04T12:00:00Z');
  const sources = [
    { id: 'imported', path: 'rules/registry.ts', marker: 'imported-rule' },
    { id: 'imported', path: 'rules/definition.ts', marker: 'imported-rule' },
  ];
  for (const candidates of [sources, sources.toReversed()]) {
    const dates = await ruleIntroductions(root, candidates);
    assert.equal(dates.get('imported')?.introducedAt, '2025-01-02T12:00:00.000Z');
  }
});

void test('shallow histories cannot mislabel the latest edit as a rule introduction', async (t) => {
  const { root, git, commit } = await history(t);
  await writeFile(join(root, 'rule.ts'), 'first\n');
  commit('2025-01-02T12:00:00Z');
  await writeFile(join(root, 'rule.ts'), 'second\n');
  commit('2025-03-04T12:00:00Z');
  const base = git('rev-parse', 'HEAD');
  await writeFile(join(root, 'rule.ts'), 'third\n');
  commit('2025-05-06T12:00:00Z');
  const clone = join(root, 'shallow');
  git('clone', '--quiet', pathToFileURL(root).href, clone);
  git('-C', clone, 'fetch', '--quiet', '--no-tags', 'origin', base);
  assert.equal(git('-C', clone, 'rev-parse', '--is-shallow-repository'), 'false');
  const dates = await ruleIntroductions(clone, [{ id: 'rule', path: 'rule.ts' }]);
  assert.equal(dates.get('rule')?.introducedAt, '2025-01-02T12:00:00.000Z');
  git('-C', clone, 'fetch', '--quiet', '--no-tags', '--depth=1', 'origin', base);
  await assert.rejects(ruleIntroductions(clone, [{ id: 'rule', path: 'rule.ts' }]), /complete Git history/u);
});

void test('a documentation directory cannot silently inherit an ancestor repository', async (t) => {
  const { root, commit } = await history(t);
  await writeFile(join(root, 'rule.ts'), 'rule\n');
  commit('2025-01-02T12:00:00Z');
  const nested = join(root, 'nested');
  await mkdir(nested);
  await assert.rejects(ruleIntroductions(nested, [{ id: 'rule', path: 'rule.ts' }]), /own Git history/u);
});
