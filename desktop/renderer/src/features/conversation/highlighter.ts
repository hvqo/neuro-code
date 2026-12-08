import { createHighlighterCore, type HighlighterCore, type LanguageRegistration } from 'shiki/core';
import { createJavaScriptRegexEngine } from 'shiki/engine/javascript';

type LanguageLoader = () => Promise<{ default: LanguageRegistration[] }>;

const LANGUAGE_LOADERS: Record<string, LanguageLoader> = {
  bash: () => import('@shikijs/langs/bash'),
  sh: () => import('@shikijs/langs/bash'),
  shell: () => import('@shikijs/langs/bash'),
  c: () => import('@shikijs/langs/c'),
  cpp: () => import('@shikijs/langs/cpp'),
  css: () => import('@shikijs/langs/css'),
  diff: () => import('@shikijs/langs/diff'),
  dockerfile: () => import('@shikijs/langs/docker'),
  docker: () => import('@shikijs/langs/docker'),
  go: () => import('@shikijs/langs/go'),
  html: () => import('@shikijs/langs/html'),
  java: () => import('@shikijs/langs/java'),
  javascript: () => import('@shikijs/langs/javascript'),
  js: () => import('@shikijs/langs/javascript'),
  json: () => import('@shikijs/langs/json'),
  jsx: () => import('@shikijs/langs/jsx'),
  markdown: () => import('@shikijs/langs/markdown'),
  md: () => import('@shikijs/langs/markdown'),
  powershell: () => import('@shikijs/langs/powershell'),
  ps1: () => import('@shikijs/langs/powershell'),
  python: () => import('@shikijs/langs/python'),
  py: () => import('@shikijs/langs/python'),
  rust: () => import('@shikijs/langs/rust'),
  rs: () => import('@shikijs/langs/rust'),
  sql: () => import('@shikijs/langs/sql'),
  toml: () => import('@shikijs/langs/toml'),
  ts: () => import('@shikijs/langs/typescript'),
  tsx: () => import('@shikijs/langs/tsx'),
  typescript: () => import('@shikijs/langs/typescript'),
  yaml: () => import('@shikijs/langs/yaml'),
  yml: () => import('@shikijs/langs/yaml'),
};

const CANONICAL_LANG: Record<string, string> = {
  sh: 'bash',
  shell: 'bash',
  docker: 'dockerfile',
  js: 'javascript',
  md: 'markdown',
  ps1: 'powershell',
  py: 'python',
  rs: 'rust',
  ts: 'typescript',
  yml: 'yaml',
};

let highlighterPromise: Promise<HighlighterCore> | null = null;
const loadedLangs = new Set<string>();

async function getHighlighter(): Promise<HighlighterCore> {
  if (!highlighterPromise) {
    highlighterPromise = createHighlighterCore({
      themes: [
        import('@shikijs/themes/github-light'),
        import('@shikijs/themes/github-dark-default'),
      ],
      langs: [],
      engine: createJavaScriptRegexEngine(),
    });
  }
  return highlighterPromise;
}

export async function highlightCodeBlock(
  code: string,
  language: string,
  theme: 'light' | 'dark',
): Promise<string | null> {
  const normalized = language.trim().toLowerCase();
  const loader = LANGUAGE_LOADERS[normalized];
  if (!loader) {
    return null;
  }

  const canonical = CANONICAL_LANG[normalized] ?? normalized;
  const highlighter = await getHighlighter();
  if (!loadedLangs.has(canonical)) {
    const mod = await loader();
    await highlighter.loadLanguage(mod.default);
    loadedLangs.add(canonical);
  }

  const shikiTheme = theme === 'dark' ? 'github-dark-default' : 'github-light';
  return highlighter.codeToHtml(code, {
    lang: canonical,
    theme: shikiTheme,
  });
}
