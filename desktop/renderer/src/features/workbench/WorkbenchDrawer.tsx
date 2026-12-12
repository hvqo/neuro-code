import { X } from 'lucide-react';
import {
  Button,
  TabsContent,
  TabsList,
  TabsRoot,
  TabsTrigger,
} from '../../design-system/primitives';
import { useT } from '../../i18n';
import { type WorkbenchTab, useLayoutStore } from '../../stores/layoutStore';
import { DiffTab } from './DiffTab';
import { PlanTab } from './PlanTab';
import { RunsTab } from './RunsTab';
import { TerminalTab } from './TerminalTab';
import { TraceTab } from './TraceTab';

export function WorkbenchDrawer() {
  const open = useLayoutStore((s) => s.workbenchOpen && s.activeView !== 'settings');
  const workbenchWidth = useLayoutStore((s) => s.workbenchWidth);
  const setOpen = useLayoutStore((s) => s.setWorkbenchOpen);
  const tab = useLayoutStore((s) => s.workbenchTab);
  const setTab = useLayoutStore((s) => s.setWorkbenchTab);
  const t = useT();

  const visible = open && tab === 'terminal';

  return (
    <aside
      aria-label="Engineering workbench"
      className="neuro-workbench-sheet flex h-full shrink-0 flex-col overflow-hidden"
      style={{ display: open ? undefined : 'none', width: `${workbenchWidth}px` }}
    >
      <TabsRoot
        value={tab}
        onValueChange={(value) => setTab(value as WorkbenchTab)}
        className="flex h-full flex-col"
      >
        <div
          className="flex h-10 shrink-0 items-center justify-between px-3"
          style={{ borderBottom: '1px solid var(--border-hairline)' }}
        >
          <TabsList className="min-w-0 overflow-x-auto whitespace-nowrap [&>button]:px-2">
            <TabsTrigger value="diff">{t('workbench.diff')}</TabsTrigger>
            <TabsTrigger value="terminal">{t('workbench.terminal')}</TabsTrigger>
            <TabsTrigger value="plan">{t('workbench.plan')}</TabsTrigger>
            <TabsTrigger value="runs">{t('workbench.runs')}</TabsTrigger>
            <TabsTrigger value="trace">{t('workbench.trace')}</TabsTrigger>
          </TabsList>

          <Button
            variant="icon"
            size="sm"
            aria-label={t('action.close')}
            onClick={() => setOpen(false)}
          >
            <X className="h-4 w-4" />
          </Button>
        </div>

        <TabsContent value="diff" className="min-h-0 flex-1 outline-none">
          {open && <DiffTab />}
        </TabsContent>
        <TabsContent
          forceMount
          value="terminal"
          className="min-h-0 flex-1 outline-none data-[state=inactive]:hidden"
        >
          <TerminalTab visible={visible} />
        </TabsContent>
        <TabsContent value="plan" className="min-h-0 flex-1 outline-none">
          {open && <PlanTab />}
        </TabsContent>
        <TabsContent value="runs" className="min-h-0 flex-1 outline-none">
          {open && <RunsTab />}
        </TabsContent>
        <TabsContent value="trace" className="min-h-0 flex-1 outline-none">
          {open && <TraceTab />}
        </TabsContent>
      </TabsRoot>
    </aside>
  );
}
