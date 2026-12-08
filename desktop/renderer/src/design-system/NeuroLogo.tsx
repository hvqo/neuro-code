import type { HTMLAttributes } from 'react';

export interface NeuroLogoProps extends HTMLAttributes<HTMLSpanElement> {
  size?: 'sm' | 'lg';
}

/**
 * Pure typographic English wordmark for Neuro Code (no decorative box or icon).
 */
export function NeuroLogo({ size = 'sm', className = '', style, ...props }: NeuroLogoProps) {
  const fontSize = size === 'lg' ? '28px' : '15px';
  return (
    <span
      className={`inline-block select-none font-semibold tracking-[-0.02em] ${className}`}
      style={{
        fontSize,
        lineHeight: 1.2,
        color: 'var(--text-primary)',
        ...style,
      }}
      {...props}
    >
      Neuro Code
    </span>
  );
}
