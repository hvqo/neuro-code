import type { HTMLAttributes } from 'react';

export interface NeuroLogoProps extends HTMLAttributes<HTMLSpanElement> {
  size?: 'sm' | 'lg';
}

/**
 * Pure typographic English wordmark ("Neuro") for Neuro Code (no decorative box or icon).
 */
export function NeuroLogo({ size = 'sm', className = '', style, ...props }: NeuroLogoProps) {
  const fontSize = size === 'lg' ? '30px' : '14.5px';
  return (
    <span
      className={`inline-block select-none font-semibold ${
        size === 'lg' ? 'tracking-[-0.03em]' : 'tracking-[-0.02em]'
      } ${className}`}
      style={{
        fontSize,
        lineHeight: 1.15,
        color: 'var(--text-primary)',
        ...style,
      }}
      {...props}
    >
      Neuro
    </span>
  );
}
