import { useCallback, useEffect, useRef, useState } from 'react';

export interface PanelResizeHandleProps {
  /** Which side panel this handle resizes: 'left' grows rightwards, 'right' grows leftwards. */
  side: 'left' | 'right';
  ariaLabel: string;
  value: number;
  min: number;
  max: number;
  onResize: (nextWidth: number) => void;
  onReset?: () => void;
}

/**
 * Tactile vertical resize handle occupying the 8px gutter between floating panels.
 * Invisible at rest; reveals a subtle centered pill indicator on hover or active drag.
 */
export function PanelResizeHandle({
  side,
  ariaLabel,
  value,
  min,
  max,
  onResize,
  onReset,
}: PanelResizeHandleProps) {
  const [dragging, setDragging] = useState(false);
  const cleanupRef = useRef<(() => void) | null>(null);
  const latestOnResizeRef = useRef(onResize);
  latestOnResizeRef.current = onResize;

  const stopDragging = useCallback(() => {
    cleanupRef.current?.();
    cleanupRef.current = null;
    setDragging(false);
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
  }, []);

  useEffect(() => {
    return () => {
      cleanupRef.current?.();
      cleanupRef.current = null;
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
    };
  }, []);

  const handleMouseDown = (event: React.MouseEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    cleanupRef.current?.();

    const startX = event.clientX;
    const startWidth = value;

    const handleMove = (moveEvent: MouseEvent) => {
      const delta = moveEvent.clientX - startX;
      const nextWidth = side === 'left' ? startWidth + delta : startWidth - delta;
      latestOnResizeRef.current(nextWidth);
    };

    const handleUp = () => {
      stopDragging();
    };

    window.addEventListener('mousemove', handleMove);
    window.addEventListener('mouseup', handleUp);
    window.addEventListener('blur', handleUp);
    cleanupRef.current = () => {
      window.removeEventListener('mousemove', handleMove);
      window.removeEventListener('mouseup', handleUp);
      window.removeEventListener('blur', handleUp);
    };

    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    setDragging(true);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? 32 : 16;
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      onResize(side === 'left' ? value - step : value + step);
    } else if (event.key === 'ArrowRight') {
      event.preventDefault();
      onResize(side === 'left' ? value + step : value - step);
    } else if (event.key === 'Home') {
      event.preventDefault();
      onResize(min);
    } else if (event.key === 'End') {
      event.preventDefault();
      onResize(max);
    } else if (event.key === 'Enter' && onReset) {
      event.preventDefault();
      onReset();
    }
  };

  return (
    <div
      role="separator"
      tabIndex={0}
      aria-label={ariaLabel}
      aria-orientation="vertical"
      aria-valuenow={Math.round(value)}
      aria-valuemin={Math.round(min)}
      aria-valuemax={Math.round(max)}
      onMouseDown={handleMouseDown}
      onDoubleClick={onReset}
      onKeyDown={handleKeyDown}
      title={onReset ? `${ariaLabel} (double-click to reset)` : ariaLabel}
      className="no-drag group relative z-10 flex w-2 shrink-0 cursor-col-resize items-center justify-center outline-none select-none"
    >
      {/* Expanded invisible hit zone overlapping 2px onto each panel edge for effortless grabbing */}
      <span className="absolute inset-y-0 -left-0.5 -right-0.5" aria-hidden="true" />
      {/* Subtle monochrome pill indicator visible on hover / keyboard focus / drag */}
      <span
        aria-hidden="true"
        className={`pointer-events-none w-[3px] rounded-full transition-[height,opacity,background-color] duration-150 ${
          dragging
            ? 'h-14 opacity-100'
            : 'h-9 opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100'
        }`}
        style={{
          backgroundColor: dragging ? 'var(--text-secondary)' : 'var(--border-strong)',
        }}
      />
    </div>
  );
}
