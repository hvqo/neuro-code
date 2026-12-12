export interface DiffLine {
  kind: 'context' | 'addition' | 'deletion' | 'note';
  text: string;
  oldLineNumber: number | null;
  newLineNumber: number | null;
}
export interface Hunk {
  header: string;
  lines: DiffLine[];
}
export interface FileDiff {
  oldPath: string;
  newPath: string;
  status: 'added' | 'deleted' | 'modified' | 'renamed';
  additions: number;
  deletions: number;
  isBinary: boolean;
  hunks: Hunk[];
}
export type FileSummary = { path: string; status: string; additions: number; deletions: number };
export const filePath = (file: FileDiff) =>
  file.newPath === '/dev/null' ? file.oldPath : file.newPath;

function unquote(path: string) {
  if (!path.startsWith('"')) return path;
  // Git core.quotePath emits octal escapes for UTF-8 bytes.
  const bytes: number[] = [];
  const encoder = new TextEncoder();
  for (const match of path.slice(1, -1).matchAll(/\\([0-7]{3}|.)|[^\\]+/g)) {
    if (!match[1]) {
      for (const byte of encoder.encode(match[0])) bytes.push(byte);
    } else if (match[1].length === 3) bytes.push(parseInt(match[1], 8));
    else
      bytes.push(
        ({ n: 10, t: 9, r: 13 } as Record<string, number>)[match[1]] ?? match[1].charCodeAt(0),
      );
  }
  return new TextDecoder().decode(new Uint8Array(bytes));
}
function pathName(value: string) {
  return unquote(value.split('\t')[0]!).replace(/^[ab]\//, '');
}

export function parseDiff(text: string, summaries: FileSummary[] = []): FileDiff[] {
  const files: FileDiff[] = [];
  let file: FileDiff | undefined, hunk: Hunk | undefined;
  let old = 0,
    next = 0,
    remainingOld = 0,
    remainingNew = 0;
  function begin(a: string, b: string): FileDiff {
    hunk = undefined;
    const item: FileDiff = {
      oldPath: a,
      newPath: b,
      status: 'modified',
      additions: 0,
      deletions: 0,
      isBinary: false,
      hunks: [],
    };
    files.push(item);
    return item;
  }
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]!;
    if (line.startsWith('diff --git ')) {
      const paths = line.slice(11).match(/^("(?:\\.|[^"\\])*"|.*?) ("(?:\\.|[^"\\])*"|b\/.*)$/);
      file = begin(pathName(paths?.[1] ?? line.slice(11)), pathName(paths?.[2] ?? line.slice(11)));
      continue;
    }
    const start = line.match(/^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/);
    if (start) {
      file ??= begin(summaries[0]?.path ?? '', summaries[0]?.path ?? '');
      old = Number(start[1]);
      next = Number(start[3]);
      remainingOld = Number(start[2] ?? 1);
      remainingNew = Number(start[4] ?? 1);
      hunk = { header: line, lines: [] };
      file.hunks.push(hunk);
      continue;
    }
    if (hunk && line.startsWith('\\ ')) {
      hunk.lines.push({ kind: 'note', text: line, oldLineNumber: null, newLineNumber: null });
      continue;
    }
    if (
      line.startsWith('--- ') &&
      lines[i + 1]?.startsWith('+++ ') &&
      (!hunk || (!remainingNew && !remainingOld))
    ) {
      if (!file || hunk) file = begin('', '');
      file.oldPath = pathName(line.slice(4));
      file.newPath = pathName(lines[++i]!.slice(4));
      if (file.oldPath === '/dev/null') file.status = 'added';
      else if (file.newPath === '/dev/null') file.status = 'deleted';
      continue;
    }
    if (!file) continue;
    if (hunk && /^[ +\-]/.test(line)) {
      const add = line[0] === '+',
        del = line[0] === '-';
      if (add) file.additions++;
      if (del) file.deletions++;
      if (!add) remainingOld--;
      if (!del) remainingNew--;
      hunk.lines.push({
        kind: add ? 'addition' : del ? 'deletion' : 'context',
        text: line.slice(1),
        oldLineNumber: add ? null : old++,
        newLineNumber: del ? null : next++,
      });
    } else if (line.startsWith('new file mode')) file.status = 'added';
    else if (line.startsWith('deleted file mode')) file.status = 'deleted';
    else if (line.startsWith('rename from ')) {
      file.status = 'renamed';
      file.oldPath = unquote(line.slice(12));
    } else if (line.startsWith('rename to ')) {
      file.status = 'renamed';
      file.newPath = unquote(line.slice(10));
    } else if (line.startsWith('Binary files ') || line === 'GIT binary patch')
      file.isBinary = true;
  }
  const merged = new Map<string, FileDiff>();
  for (const item of files) {
    const prior = merged.get(filePath(item));
    if (!prior) merged.set(filePath(item), item);
    else {
      prior.hunks.push(...item.hunks);
      prior.additions += item.additions;
      prior.deletions += item.deletions;
      prior.isBinary ||= item.isBinary;
    }
  }
  for (const item of summaries) {
    if (merged.has(item.path)) continue;
    const missing = begin(item.path, item.path);
    missing.status =
      item.status === 'created' || item.status === 'added'
        ? 'added'
        : item.status === 'deleted'
          ? 'deleted'
          : 'modified';
    missing.additions = item.additions;
    missing.deletions = item.deletions;
    merged.set(item.path, missing);
  }
  return [...merged.values()];
}

export interface DiffPair {
  left?: DiffLine;
  right?: DiffLine;
}
export function pairLines(lines: DiffLine[]): DiffPair[] {
  const result: DiffPair[] = [];
  let i = 0;
  while (i < lines.length) {
    if (lines[i]!.kind === 'context' || lines[i]!.kind === 'note') {
      result.push({ left: lines[i], right: lines[i] });
      i++;
      continue;
    }
    const left: DiffLine[] = [],
      right: DiffLine[] = [];
    while (lines[i]?.kind === 'deletion') left.push(lines[i++]!);
    while (lines[i]?.kind === 'addition') right.push(lines[i++]!);
    for (let j = 0; j < Math.max(left.length, right.length); j++)
      result.push({ left: left[j], right: right[j] });
  }
  return result;
}
