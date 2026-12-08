import { X } from 'lucide-react';
import { Button, TabsContent, TabsList, TabsRoot, TabsTrigger } from '../../design-system/primitives';
import { type WorkbenchTab, useLayoutStore } from '../../stores/layoutStore';
import { DiffTab } from './DiffTab';
import { PlanTab } from './PlanTab';
import { TerminalTab } from './TerminalTab';
import { TraceTab } from './TraceTab';

export function WorkbenchDrawer() {
  const open = useLayoutStore((s) => s.workbenchOpen);
  const setOpen = useLayoutStore((s) => s.setWorkbenchOpen);
  const tab = useLayoutStore((s) => s.workbenchTab);
  const setTab = useLayoutStore((s) => s.setWorkbenchTab);

  if (!open) {
    return null;
  }

  return (
    <aside
      aria-label="Engineering workbench"
      className="flex h-full w-[420px] shrink-0 flex-col overflow-hidden"
      style={{
        backgroundColor: 'var(--bg-canvas)',
        borderRadius: 'var(--radius-canvas)',
        boxShadow: 'var(--shadow-canvas)',
      }}
    >
      <TabsRoot
        value={tab}
        onValueChange={(value) => setTab(value as WorkbenchTab)}
        className="flex h-full flex-col"
      >
        <div
          className="flex h-11 shrink-0 items-center justify-between border-b px-3"
          style={{ borderColor: 'var(--border-hairline)' }}
        >
          <TabsList>
            <TabsTrigger value="diff">Diff</TabsTrigger>
            <TabsTrigger value="terminal">Terminal</TabsTrigger>
            <TabsTrigger value="plan">Plan</TabsTrigger>
            <TabsTrigger value="trace">Trace</TabsTrigger>
          </TabsList>

          <Button
            variant="icon"
            size="sm"
            aria-label="Close workbench"
            onClick={() => setOpen(false)}
          >
            <X className="h-4 w-4" />
          </Button>
        </div>

        <TabsContent value="diff" className="min-h-0 flex-1 outline-none">
          <DiffTab />
        </TabsContent>
        <TabsContent value="terminal" className="min-h-0 flex-1 outline-none">
          <TerminalTab />
        </TabsContent>
        <TabsContent value="plan" className="min-h-0 flex-1 outline-none">
          <PlanTab />
        </TabsContent>
        <TabsContent value="trace" className="min-h-0 flex-1 outline-none">
          <TraceTab />
        </TabsContent>
      </TabsRoot>
    </aside>
  );
}
