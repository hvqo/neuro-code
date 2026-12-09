import { Check, Copy } from 'lucide-react';
import { memo, useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { highlightCodeBlock } from './highlighter';

function CodeBlock({ language, code }: { language: string; code: string }) {
  const theme = useLayoutStore((s) => s.theme);
  const t = useT();
  const [highlighted, setHighlighted] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let cancelled = false;
    highlightCodeBlock(code, language || 'text', theme)
      .then((html) => {
        if (!cancelled) setHighlighted(html);
      })
      .catch(() => {
        // Fallback cleanly to plain monospace code for unsupported language tags.
        if (!cancelled) setHighlighted(null);
      });
    return () => {
      cancelled = true;
    };
  }, [code, language, theme]);

  const handleCopy = () => {
    void navigator.clipboard?.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div
      className="my-3 overflow-hidden rounded-[12px]"
      style={{
        backgroundColor: 'var(--bg-surface-well)',
        boxShadow: 'var(--shadow-card)',
      }}
    >
      <div
        className="border-hairline-b flex items-center justify-between px-3 py-1.5"
        style={{ backgroundColor: 'var(--bg-surface-subtle)' }}
      >
        <span className="font-mono text-[11.5px] font-medium" style={{ color: 'var(--text-muted)' }}>
          {language || 'text'}
        </span>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex cursor-pointer items-center gap-1 rounded-full px-2 py-0.5 text-[11.5px] font-medium transition-[background-color,color,transform] duration-150 active:scale-[0.96] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
          style={{ color: 'var(--text-secondary)' }}
        >
          {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
          {copied ? t('action.copied') : t('action.copy')}
        </button>
      </div>

      {highlighted ? (
        <div
          className="overflow-x-auto px-3.5 py-3 leading-relaxed [&_pre]:!m-0 [&_pre]:!bg-transparent [&_pre]:!p-0"
          style={{ fontSize: 'var(--font-code)' }}
          dangerouslySetInnerHTML={{ __html: highlighted }}
        />
      ) : (
        <pre
          className="m-0 overflow-x-auto px-3.5 py-3 font-mono leading-relaxed"
          style={{ fontSize: 'var(--font-code)' }}
        >
          <code>{code}</code>
        </pre>
      )}
    </div>
  );
}

export const MarkdownContent = memo(function MarkdownContent({ content }: { content: string }) {
  return (
    <div className="neuro-markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          code({ className, children, ...props }) {
            const match = /language-([\w-]+)/.exec(className || '');
            const text = String(children).replace(/\n$/, '');
            const isBlock = Boolean(match) || text.includes('\n');
            if (isBlock) {
              return <CodeBlock language={match?.[1] ?? 'text'} code={text} />;
            }
            return (
              <code className={className} {...props}>
                {children}
              </code>
            );
          },
          a({ href, children, ...props }) {
            return (
              <a
                href={href}
                onClick={(event) => {
                  if (href && window.neuroDesktop) {
                    event.preventDefault();
                    void window.neuroDesktop.openExternal(href);
                  }
                }}
                target="_blank"
                rel="noreferrer"
                {...props}
              >
                {children}
              </a>
            );
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
});
