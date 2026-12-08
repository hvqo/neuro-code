import { forwardRef, type ButtonHTMLAttributes } from 'react';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'icon' | 'circle';
export type ButtonSize = 'sm' | 'md';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'secondary', size = 'md', className = '', type = 'button', style, ...props },
  ref,
) {
  const base =
    'inline-flex items-center justify-center gap-1.5 font-medium transition-colors select-none cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-strong)]';

  const variantClasses: Record<ButtonVariant, string> = {
    primary:
      'rounded-full bg-[var(--accent-solid-bg)] text-[var(--accent-solid-fg)] hover:bg-[var(--accent-solid-hover)]',
    secondary:
      'rounded-full bg-[var(--bg-surface-soft)] text-[var(--text-primary)] hover:bg-[var(--bg-active)]',
    ghost:
      'rounded-lg bg-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]',
    icon:
      'rounded-lg bg-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]',
    circle:
      'rounded-full bg-[var(--accent-solid-bg)] text-[var(--accent-solid-fg)] hover:bg-[var(--accent-solid-hover)]',
  };

  const sizeClasses: Record<ButtonVariant, Record<ButtonSize, string>> = {
    primary: { sm: 'h-7 px-3 text-xs', md: 'h-8 px-4 text-[13px]' },
    secondary: { sm: 'h-7 px-3 text-xs', md: 'h-8 px-3.5 text-[13px]' },
    ghost: { sm: 'h-7 px-2 text-xs', md: 'h-8 px-2.5 text-[13px]' },
    icon: { sm: 'h-7 w-7', md: 'h-8 w-8' },
    circle: { sm: 'h-7 w-7', md: 'h-8 w-8' },
  };

  return (
    <button
      ref={ref}
      type={type}
      className={`${base} ${variantClasses[variant]} ${sizeClasses[variant][size]} ${className}`.trim()}
      style={style}
      {...props}
    />
  );
});
