import { useEffect, useRef, useState } from 'react';
import { readComposerDraft, saveComposerDraft as save } from '../../stores/layoutStore';
import { useT } from '../../i18n';
import { notifyError } from '../../stores/toastStore';
import type { DesktopHttpClient } from '../../transport/http';
import type { AttachmentUploadRequest } from '../../transport/generated';

import type { PendingAttachment as Attachment } from '../../stores/streamStore';
export function localFile(path: string): Attachment {
  return { path, name: path.split(/[\\/]/).pop() || path };
}

export function useDraft(key: string) {
  const [initial] = useState(() => readComposerDraft(key));
  const [text, setText] = useState(initial?.text ?? '');
  const [attachments, setAttachments] = useState<Attachment[]>(initial?.attachments ?? []);
  const latest = useRef({ text, attachments });
  const saved = useRef(false);
  const failed = useRef(false);
  const t = useT();
  useEffect(() => {
    latest.current = { text, attachments };
    saved.current = false;
    const flush = () => {
      if (!saved.current && !save(key, latest.current) && !failed.current) {
        failed.current = true;
        notifyError(t('composer.draftFull'));
      }
    };
    const timer = setTimeout(flush, 300);
    window.addEventListener('pagehide', flush);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('pagehide', flush);
    };
  }, [key, text, attachments]);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (!saved.current) save(key, latest.current);
    };
  }, [key]);
  function clear() {
    if (latest.current.text !== text || latest.current.attachments !== attachments) return;
    saved.current = true;
    save(key, { text: '', attachments: [] });
    if (mounted.current) {
      setText('');
      setAttachments([]);
    }
  }
  // Navigation actions can unmount the input before React commits the edited text.
  function replaceText(value: string) {
    latest.current = { text: value, attachments };
    saved.current = false;
    setText(value);
  }
  return { text, setText: replaceText, attachments, setAttachments, clear };
}

function dataUrl(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}
export function useFileInput(
  client: DesktopHttpClient | null | undefined,
  add: (items: Attachment[]) => void,
) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const active = useRef(false);
  async function attach(files: File[], paste: boolean) {
    if (active.current || !files.length) return;
    active.current = true;
    setBusy(true);
    try {
      const items: Attachment[] = [];
      for (const file of files.slice(0, 16)) {
        try {
          let path = '';
          if (!paste) {
            try {
              path = window.neuroDesktop?.getPathForFile?.(file) ?? '';
            } catch {
              /* Fall back to upload for images. */
            }
          }
          const image = /^image\/(png|jpeg|gif|webp)$/.test(file.type);
          if (path && !image) {
            items.push(localFile(path));
            continue;
          }
          if (!image || !file.size || file.size > 5 * 1024 * 1024) {
            notifyError(t('composer.unsupported'));
            continue;
          }
          const preview = await dataUrl(file);
          if (!path) {
            if (!client) throw new Error(t('composer.mediaError'));
            const result = await client.uploadAttachment({
              filename: file.name || 'clipboard',
              mime_type: file.type as AttachmentUploadRequest['mime_type'],
              data: preview.slice(preview.indexOf(',') + 1),
            });
            path = result.path;
          }
          items.push({ path, name: file.name || localFile(path).name, preview });
        } catch (error) {
          notifyError(t('composer.mediaError'), error);
        }
      }
      add(items);
    } finally {
      active.current = false;
      setBusy(false);
    }
  }
  return { drag, setDrag, busy, attach };
}
