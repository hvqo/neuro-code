import { useLayoutStore } from '../stores/layoutStore';
import { useStreamStore } from '../stores/streamStore';
import { notifyError, notifyInfo, notifySuccess } from '../stores/toastStore';
import { translate, useT } from '../i18n';
import { useServer } from './ServerContext';
import type { Editor } from '../../../electron/bridge';

export function useSwitchWorkspace() {
  const { connection, switchWorkspace } = useServer();
  const t = useT();
  return async (root?: string) => {
    const bridge = window.neuroDesktop;
    if (!bridge) {
      notifyInfo(t('native.desktopOnly'));
      return;
    }
    if (root === connection?.workspace && root) return;
    if (Object.values(useStreamStore.getState().sessions).some((s) => s.isStreaming)) {
      notifyInfo(t('native.busy'));
      return;
    }
    try {
      const next = await switchWorkspace(async () =>
        root
          ? await bridge.switchWorkspace(root)
          : (await bridge.selectWorkspaceDirectory()).connection,
      );
      if (!next) return;
      notifySuccess(t('native.switched'), next.workspace);
    } catch {
      notifyError(t('native.workspaceFailed'), root);
    }
  };
}

export function localPath(root: string, relative: string) {
  if (
    !root ||
    !relative ||
    /^(?:[a-z]:|[\\/])/i.test(relative) ||
    relative.split(/[\\/]/).includes('..')
  )
    return '';
  return root.replace(/[\\/]+$/, '') + '/' + relative;
}

export async function openLocal(
  path: string,
  line?: number,
  mode: Editor | 'reveal' = useLayoutStore.getState().defaultEditor,
) {
  const { language } = useLayoutStore.getState();
  const bridge = window.neuroDesktop;
  if (!bridge) {
    notifyInfo(translate(language, 'native.desktopOnly'));
    return;
  }
  try {
    if (!path) throw new Error();
    const result =
      mode === 'reveal'
        ? await bridge.revealInFileManager(path)
        : await bridge.openInEditor({ path, line, editor: mode });
    if (result.ok) return;
    if (result.code === 'editor_missing') {
      notifyError(translate(language, 'native.missing'), undefined, {
        label: translate(language, 'native.fallback'),
        onClick: () => void openLocal(path, undefined, 'system'),
      });
    } else
      notifyError(
        translate(language, result.code === 'invalid_path' ? 'native.unavailable' : 'native.error'),
      );
  } catch {
    notifyError(translate(language, 'native.error'));
  }
}
