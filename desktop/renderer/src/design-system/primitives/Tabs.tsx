import * as RadixTabs from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';

export const TabsRoot = RadixTabs.Root;
export const TabsContent = RadixTabs.Content;

export function TabsList({
  children,
  className = '',
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <RadixTabs.List
      className={`inline-flex items-center gap-0.5 rounded-full p-0.5 ${className}`.trim()}
      style={{ backgroundColor: 'var(--bg-surface-soft)' }}
    >
      {children}
    </RadixTabs.List>
  );
}

export function TabsTrigger({
  value,
  children,
  className = '',
}: {
  value: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <RadixTabs.Trigger
      value={value}
      className={`cursor-pointer rounded-full px-3 py-1 text-xs font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--bg-canvas)] data-[state=active]:text-[var(--text-primary)] data-[state=active]:shadow-xs ${className}`.trim()}
    >
      {children}
    </RadixTabs.Trigger>
  );
}
