import { FileText, ImageOff } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Dialog } from '../../design-system/primitives';
import { useT } from '../../i18n';
import type { PendingAttachment } from '../../stores/streamStore';
import type { SessionMessageAttachmentSchema } from '../../transport/generated';
import type { DesktopHttpClient } from '../../transport/http';

type Source = { client: DesktopHttpClient | null; sessionId: string | null };
type Item = { id: string; name: string; image: boolean; preview?: string; expired?: boolean };

function Thumbnail({ client, sessionId, item }: Source & { item: Item }) {
  const t = useT();
  const [url, setUrl] = useState(item.preview);
  const [failed, setFailed] = useState(item.expired);
  const [open, setOpen] = useState(false);
  const target = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (item.preview || item.expired || !client || !sessionId) return;
    const abort = new AbortController();
    let blobUrl: string | undefined;
    setUrl(undefined);
    setFailed(false);
    const load = async () => {
      try {
        const blob = await client.getSessionAttachment(sessionId, item.id, abort.signal);
        if (abort.signal.aborted) return;
        blobUrl = URL.createObjectURL(blob);
        setUrl(blobUrl);
      } catch {
        if (!abort.signal.aborted) setFailed(true);
      }
    };
    let observer: IntersectionObserver | undefined;
    if (target.current && typeof IntersectionObserver !== 'undefined') {
      observer = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) {
            observer?.disconnect();
            void load();
          }
        },
        { rootMargin: '300px' },
      );
      observer.observe(target.current);
    } else void load();
    return () => {
      observer?.disconnect();
      abort.abort();
      if (blobUrl) URL.revokeObjectURL(blobUrl);
    };
  }, [client, sessionId, item.id, item.preview, item.expired]);
  return (
    <div ref={target} className="min-w-0">
      {failed ? (
        <span
          className="flex items-center gap-1 rounded-lg bg-[var(--bg-hover)] p-2 text-xs text-[var(--text-muted)]"
          title={item.name}
        >
          <ImageOff size={14} />
          {t('attachment.expired')}
        </span>
      ) : url ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label={t('attachment.preview') + ' ' + item.name}
          className="block w-full cursor-zoom-in overflow-hidden rounded-xl"
        >
          <img
            className="max-h-48 w-full object-contain"
            src={url}
            alt={item.name}
            onError={() => setFailed(true)}
          />
        </button>
      ) : (
        <div className="h-24 rounded-xl bg-[var(--bg-hover)]" aria-busy="true" />
      )}
      {open && url && (
        <Dialog
          open={open}
          onOpenChange={setOpen}
          title={t('attachment.preview')}
          description={item.name}
          maxWidthClass="max-w-5xl"
        >
          <img
            className="mx-auto max-h-[75vh] max-w-full rounded-lg object-contain"
            src={url}
            alt={item.name}
          />
        </Dialog>
      )}
    </div>
  );
}

export function MessageAttachments({
  client,
  sessionId,
  stored,
  pending,
}: Source & { stored?: SessionMessageAttachmentSchema[]; pending?: PendingAttachment[] }) {
  const items: Item[] =
    stored?.map((a) => ({
      id: a.attachment_id,
      name: a.filename,
      image: a.kind === 'image',
      expired: !a.available,
    })) ??
    pending?.map((a) => ({ id: a.path, name: a.name, image: !!a.preview, preview: a.preview })) ??
    [];
  if (!items.length) return null;
  const images = items.filter((a) => a.image);
  return (
    <div className="mb-2 flex flex-wrap gap-1.5 whitespace-normal">
      {images.length > 0 && (
        <div
          className={
            'grid max-w-full gap-1.5 ' +
            (images.length === 1 ? 'w-52 grid-cols-1' : 'w-72 grid-cols-2')
          }
        >
          {images.map((item) => (
            <Thumbnail
              key={item.id + String(item.expired)}
              client={client}
              sessionId={sessionId}
              item={item}
            />
          ))}
        </div>
      )}
      {items
        .filter((item) => !item.image)
        .map((item) => (
          <span
            key={item.id}
            className="inline-flex max-w-full items-center gap-1 rounded-lg border border-[var(--border-hairline)] px-2 py-1 text-xs"
          >
            <FileText size={13} />
            <span className="truncate">{item.name}</span>
          </span>
        ))}
    </div>
  );
}
