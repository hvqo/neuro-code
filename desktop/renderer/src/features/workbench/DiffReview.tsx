import { localPath, openLocal } from '../../app/native';
import { ChevronDown, ChevronRight, ExternalLink, FolderSearch } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Button } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { highlightDiffLines } from '../conversation/highlighter';
import {
  filePath,
  pairLines,
  parseDiff,
  type DiffLine,
  type FileDiff,
  type FileSummary,
} from './parseDiff';

type Tokens = NonNullable<Awaited<ReturnType<typeof highlightDiffLines>>>[number];
const batch = 500;

function HunkLines({ file, split }: { file: FileDiff; split: boolean }) {
  const t = useT();
  const theme = useLayoutStore((s) => s.theme);
  const [limit, setLimit] = useState(batch);
  const [colors, setColors] = useState<Map<DiffLine, Tokens>>();
  const lines = useMemo(() => file.hunks.flatMap((h) => h.lines), [file]);
  useEffect(() => {
    setColors(undefined);
    if (
      !lines.length ||
      lines.length > 800 ||
      lines.some((line) => line.text.length > 1000) ||
      lines.reduce((sum, l) => sum + l.text.length, 0) > 64000
    )
      return;
    let cancelled = false;
    const timer = setTimeout(() => {
      // Tokenize old and new independently so deleted text cannot affect new syntax.
      const highlighted = new Map<DiffLine, Tokens>();
      void Promise.all(
        (['deletion', 'addition'] as const).map(async (side) => {
          const source = lines.filter((line) => line.kind === side || line.kind === 'context');
          const tokens = await highlightDiffLines(
            source.map((line) => line.text).join('\n'),
            filePath(file),
            theme,
          );
          tokens?.forEach((row, i) => {
            if (source[i]) highlighted.set(source[i], row);
          });
        }),
      )
        .then(() => {
          if (!cancelled) setColors(highlighted);
        })
        .catch(() => {
          /* Unknown grammars render as text. */
        });
    }, 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [lines, file, theme]);
  const number = (n: number | null) => (
    <span className="inline-block w-[5ch] shrink-0 select-none pr-2 text-right text-[var(--text-muted)]">
      {n}
    </span>
  );
  function cell(line?: DiffLine, side?: 'old' | 'new') {
    if (!line) return <div className="bg-[var(--bg-surface-soft)]" />;
    const add = line.kind === 'addition',
      del = line.kind === 'deletion';
    const tokens = colors?.get(line);
    return (
      <div
        className="flex whitespace-pre px-2"
        style={{
          background: add ? 'var(--diff-add-bg)' : del ? 'var(--diff-del-bg)' : undefined,
          color: add ? 'var(--diff-add-fg)' : del ? 'var(--diff-del-fg)' : undefined,
        }}
      >
        {side !== 'new' && number(line.oldLineNumber)}
        {side !== 'old' && number(line.newLineNumber)}
        <span className="inline-block w-[2ch] shrink-0 select-none">
          {add ? '+' : del ? '-' : ' '}
        </span>
        <code>
          {tokens
            ? tokens.map((token, i) => (
                <span key={i} style={{ color: token.color }}>
                  {token.content}
                </span>
              ))
            : line.text}
        </code>
      </div>
    );
  }
  let remaining = limit;
  if (file.isBinary || !file.hunks.length)
    return (
      <p className="p-3 text-xs text-[var(--text-muted)]">
        {t(file.isBinary ? 'diff.binary' : 'diff.omitted')}
      </p>
    );
  return (
    <div className="min-w-0 overflow-x-auto font-mono text-[length:var(--font-code)] leading-[1.65]">
      <div className="min-w-full w-max">
        {file.hunks.map((hunk, index) => {
          if (remaining <= 0) return null;
          const visible = hunk.lines.slice(0, remaining);
          remaining -= visible.length;
          return (
            <div key={index}>
              <div className="bg-[var(--bg-surface-soft)] px-3 py-1 text-[var(--text-muted)]">
                {hunk.header}
              </div>
              {split ? (
                <div className="grid min-w-[680px] grid-cols-[repeat(2,minmax(max-content,1fr))]">
                  {pairLines(visible).map((row, i) => (
                    <div key={i} className="contents">
                      {cell(row.left, 'old')}
                      <div className="border-l border-[var(--border-hairline)]">
                        {cell(row.right, 'new')}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                visible.map((line, i) => <div key={i}>{cell(line)}</div>)
              )}
            </div>
          );
        })}
      </div>
      {limit < lines.length && (
        <Button size="sm" className="m-2" onClick={() => setLimit(limit + batch)}>
          {t('diff.more')}
        </Button>
      )}
    </div>
  );
}

export function DiffReview({
  root,
  text,
  files,
  empty,
}: {
  root: string;
  text: string;
  files: FileSummary[];
  empty: string;
}) {
  const t = useT();
  const [split, setSplit] = useState(false);
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const refs = useRef(new Map<string, HTMLElement>());
  const parsed = useMemo(() => parseDiff(text, files), [text, files]);
  if (!parsed.length)
    return <p className="py-10 text-center text-[13px] text-[var(--text-muted)]">{empty}</p>;
  function toggle(path: string, hide: boolean) {
    setClosed((prev) => {
      const copy = new Set(prev);
      if (hide) copy.add(path);
      else copy.delete(path);
      return copy;
    });
  }
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col text-xs">
      <div className="flex flex-wrap items-center gap-1 border-b border-[var(--border-hairline)] px-2 py-1.5">
        <div className="neuro-acrylic-card inline-flex rounded-full p-0.5">
          {[false, true].map((mode) => (
            <button
              key={String(mode)}
              type="button"
              aria-pressed={mode === split}
              onClick={() => setSplit(mode)}
              className="rounded-full px-2.5 py-1 aria-pressed:bg-[var(--bg-active-nav)]"
            >
              {t(mode ? 'diff.split' : 'diff.unified')}
            </button>
          ))}
        </div>
        <Button className="ml-auto" size="sm" variant="ghost" onClick={() => setClosed(new Set())}>
          {t('diff.expand')}
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setClosed(new Set(parsed.map(filePath)))}>
          {t('diff.collapse')}
        </Button>
      </div>
      <nav
        aria-label={t('diff.index')}
        className="max-h-[25%] shrink-0 overflow-y-auto border-b border-[var(--border-hairline)] px-2 py-1.5"
      >
        {parsed.map((file) => {
          const path = filePath(file);
          return (
            <button
              key={path}
              type="button"
              className="flex w-full items-center justify-between gap-3 rounded-lg px-2 py-1 font-mono hover:bg-[var(--bg-hover)]"
              onClick={() => {
                toggle(path, false);
                requestAnimationFrame(() =>
                  refs.current.get(path)?.scrollIntoView?.({ block: 'start' }),
                );
              }}
            >
              <span className="truncate">{path}</span>
              <span className="shrink-0 tabular-nums">
                +{file.additions} -{file.deletions}
              </span>
            </button>
          );
        })}
      </nav>
      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-2">
        {parsed.map((file) => {
          const target = localPath(root, filePath(file));
          const first = file.hunks[0]?.lines.find(
            (l) => l.kind === 'addition' || l.kind === 'deletion',
          );
          const line = Math.max(
            1,
            first?.newLineNumber ?? Number(file.hunks[0]?.header.match(/\+(\d+)/)?.[1] ?? 1),
          );
          const path = filePath(file),
            hidden = closed.has(path);
          return (
            <section
              key={path}
              ref={(el) => {
                if (el) refs.current.set(path, el);
                else refs.current.delete(path);
              }}
              className="overflow-hidden rounded-2xl border border-[var(--border-hairline)]"
            >
              <div className="flex items-center pr-2">
                <button
                  type="button"
                  className="flex min-w-0 flex-1 items-center gap-2 px-2.5 py-2.5 hover:bg-[var(--bg-hover)]"
                  aria-expanded={!hidden}
                  onClick={() => toggle(path, !hidden)}
                >
                  {hidden ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
                  <span className="min-w-0 flex-1 truncate text-left font-mono" title={path}>
                    {file.status === 'renamed' ? file.oldPath + ' → ' : ''}
                    {path}
                  </span>
                  <span className="text-[var(--text-muted)]">{t(`diff.${file.status}`)}</span>
                  <span className="text-[var(--diff-add-fg)]">+{file.additions}</span>
                  <span className="text-[var(--diff-del-fg)]">-{file.deletions}</span>
                </button>
                {window.neuroDesktop && file.status !== 'deleted' && target && (
                  <>
                    <Button
                      variant="icon"
                      size="sm"
                      title={t('native.open')}
                      aria-label={t('native.open') + ' ' + path}
                      onClick={() => void openLocal(target, line)}
                    >
                      <ExternalLink size={14} />
                    </Button>
                    <Button
                      variant="icon"
                      size="sm"
                      title={t('native.reveal')}
                      aria-label={t('native.reveal') + ' ' + path}
                      onClick={() => void openLocal(target, undefined, 'reveal')}
                    >
                      <FolderSearch size={14} />
                    </Button>
                  </>
                )}
              </div>
              {!hidden && <HunkLines file={file} split={split} />}
            </section>
          );
        })}
      </div>
    </div>
  );
}
