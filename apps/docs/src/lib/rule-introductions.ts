import { execFile } from 'node:child_process';
import { realpath } from 'node:fs/promises';
import { promisify } from 'node:util';

const git = promisify(execFile);

export interface RuleHistorySource {
  readonly id: string;
  readonly path: string;
  readonly marker?: string;
}

export interface RuleIntroduction {
  readonly introducedAt: string;
  readonly commit: string;
}

export async function ruleIntroductions(
  repositoryDirectory: string,
  sources: readonly RuleHistorySource[],
): Promise<ReadonlyMap<string, RuleIntroduction | null>> {
  const options = {
    cwd: repositoryDirectory,
    encoding: 'utf8' as const,
    timeout: 30_000,
    maxBuffer: 1024 * 1024,
  };
  const [{ stdout: root }, { stdout: shallow }] = await Promise.all([
    git('git', ['rev-parse', '--show-toplevel'], options),
    git('git', ['rev-parse', '--is-shallow-repository'], options),
  ]);
  if (await realpath(root.trim()) !== await realpath(repositoryDirectory)) {
    throw new Error('Rule introduction dates must use the documentation repository’s own Git history.');
  }
  if (shallow.trim() !== 'false') {
    throw new Error('Rule introduction dates require complete Git history; use checkout fetch-depth: 0.');
  }

  const added = await oldestAdditions(new Set(sources.map((source) => source.path)), options);
  const result = new Map<string, RuleIntroduction | null>();
  const pending = sources.values();
  await Promise.all(Array.from({ length: Math.min(4, sources.length) }, async () => {
    for (const source of pending) {
      const first = source.marker === undefined
        ? added.get(source.path)
        : await firstMention(source, source.marker, options);
      if (!first) {
        if (!result.has(source.id)) result.set(source.id, null);
        continue;
      }
      const match = /^(?<commit>[a-f0-9]{40}) (?<timestamp>\d+)$/u.exec(first);
      const { commit, timestamp } = match?.groups ?? {};
      const epochSeconds = Number(timestamp);
      if (!commit || Number.isNaN(epochSeconds)) throw new Error(`Invalid introduction history for ${source.id}.`);
      const candidate = {
        commit,
        introducedAt: new Date(epochSeconds * 1000).toISOString(),
      };
      const previous = result.get(source.id);
      if (!previous || candidate.introducedAt < previous.introducedAt ||
        (candidate.introducedAt === previous.introducedAt && candidate.commit < previous.commit)) {
        result.set(source.id, candidate);
      }
    }
  }));
  return result;
}

interface GitOptions {
  readonly cwd: string;
  readonly encoding: 'utf8';
  readonly timeout: number;
  readonly maxBuffer: number;
}

async function firstMention(source: RuleHistorySource, marker: string, options: GitOptions): Promise<string | undefined> {
  const { stdout, stderr } = await git('git', [
    'log', '--first-parent', '--follow', '--find-renames', '--format=%H %ct', '-S', marker, '--', source.path,
  ], options);
  if (stderr.trim()) throw new Error(`Incomplete introduction history for ${source.id}: ${stderr.trim()}`);
  return stdout.trim().split('\n').at(-1);
}

async function oldestAdditions(paths: ReadonlySet<string>, options: GitOptions): Promise<ReadonlyMap<string, string>> {
  const { stdout, stderr } = await git('git', [
    'log', '--first-parent', '--name-status', '-z', '--diff-filter=AR', '--find-renames', '-l0', '--format=%H %ct',
  ], { ...options, maxBuffer: 64 * 1024 * 1024 });
  if (stderr.trim()) throw new Error(`Incomplete introduction history: ${stderr.trim()}`);
  const added = new Map<string, string>();
  const currentPathsByOldName = new Map([...paths].map((path) => [path, [path]]));
  const fields = stdout.split('\0').values();
  let commit = '';
  for (const field of fields) {
    const value = field.trimStart();
    if (/^[a-f0-9]{40} \d+$/u.test(value)) {
      commit = value;
    } else if (value === 'A') {
      for (const path of currentPathsByOldName.get(fields.next().value ?? '') ?? []) added.set(path, commit);
    } else if (/^R\d+$/u.test(value)) {
      const from = fields.next().value ?? '';
      const to = fields.next().value ?? '';
      const current = currentPathsByOldName.get(to);
      if (current) {
        currentPathsByOldName.delete(to);
        currentPathsByOldName.set(from, [...(currentPathsByOldName.get(from) ?? []), ...current]);
      }
    } else if (value !== '') {
      throw new Error(`Unexpected introduction history: ${value}`);
    }
  }
  return added;
}
