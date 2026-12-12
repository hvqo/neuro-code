import { highlightDiffLines } from '../conversation/highlighter';
import { expect, it } from 'vitest';
import { pairLines, parseDiff } from './parseDiff';

it('keeps independent line numbers and pairs replacements with padding', () => {
  const [file] = parseDiff(
    [
      'diff --git a/src/a.ts b/src/a.ts',
      '--- a/src/a.ts',
      '+++ b/src/a.ts',
      '@@ -7,4 +10,3 @@ fn',
      ' unchanged',
      '-remove A',
      '-remove B',
      '+insert',
      ' tail',
      '@@ -20 +31,2 @@',
      '-old',
      '+first',
      '+second',
      '\\ No newline at end of file',
    ].join('\r\n'),
  );
  expect(file).toMatchObject({
    oldPath: 'src/a.ts',
    newPath: 'src/a.ts',
    status: 'modified',
    additions: 3,
    deletions: 3,
    isBinary: false,
  });
  const first = file!.hunks[0]!.lines;
  expect(first.map((l) => [l.kind, l.oldLineNumber, l.newLineNumber])).toEqual([
    ['context', 7, 10],
    ['deletion', 8, null],
    ['deletion', 9, null],
    ['addition', null, 11],
    ['context', 10, 12],
  ]);
  expect(pairLines(first).map((p) => [p.left?.text, p.right?.text])).toEqual([
    ['unchanged', 'unchanged'],
    ['remove A', 'insert'],
    ['remove B', undefined],
    ['tail', 'tail'],
  ]);
  const second = pairLines(file!.hunks[1]!.lines);
  expect(second[0]?.left?.oldLineNumber).toBe(20);
  expect(second[1]?.right?.newLineNumber).toBe(32);
  expect(second[1]?.left).toBeUndefined();
  expect(second[2]?.left?.kind).toBe('note');
});

it('recognizes additions, deletions, renames and binary files even without hunks', () => {
  const files = parseDiff(
    [
      'diff --git a/new b/new',
      'new file mode 100644',
      '--- /dev/null',
      '+++ b/new',
      '@@ -0,0 +1 @@',
      '+new',
      'diff --git a/gone b/gone',
      'deleted file mode 100644',
      '--- a/gone',
      '+++ /dev/null',
      '@@ -1 +0,0 @@',
      '-gone',
      'diff --git a/old name b/new name',
      'similarity index 100%',
      'rename from old name',
      'rename to new name',
      'diff --git a/photo.png b/photo.png',
      'Binary files a/photo.png and b/photo.png differ',
    ].join('\n'),
  );
  expect(files).toMatchObject([
    { status: 'added', newPath: 'new', oldPath: '/dev/null', additions: 1 },
    { status: 'deleted', oldPath: 'gone', newPath: '/dev/null', deletions: 1 },
    { status: 'renamed', oldPath: 'old name', newPath: 'new name', hunks: [] },
    { status: 'modified', isBinary: true, hunks: [] },
  ]);
});

it('decodes Git quoted paths, handles patch-like content, repeated sections and summary-only files', () => {
  const patch = [
    'diff --git "a/\\346\\226\\207" "b/\\346\\226\\207"',
    '--- "a/\\346\\226\\207"',
    '+++ "b/\\346\\226\\207"',
    '@@ -1 +1 @@',
    '--- code',
    '+++ code',
  ].join('\n');
  const files = parseDiff(patch + '\n' + patch, [
    { path: 'extra', status: 'created', additions: 0, deletions: 0 },
  ]);
  expect(files).toMatchObject([
    { newPath: '文', additions: 2, deletions: 2 },
    { newPath: 'extra', status: 'added' },
  ]);
  expect(files[0]?.hunks).toHaveLength(2);
  expect(parseDiff('')).toEqual([]);
});

it('loads the shared Shiki grammar by extension and leaves unknown languages unstyled', async () => {
  const text = 'const value = 42;';
  const tokens = await highlightDiffLines(text, 'src/index.ts', 'light');
  expect(tokens?.[0]?.map((token) => token.content).join('')).toBe(text);
  expect(new Set(tokens?.[0]?.map((token) => token.color)).size).toBeGreaterThan(1);
  expect(await highlightDiffLines(text, 'data.unknown', 'dark')).toBeNull();
});
