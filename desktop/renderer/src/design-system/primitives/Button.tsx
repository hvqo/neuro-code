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
    'inline-flex items-center justify-center gap-1.5 font-medium tracking-[-0.01em] transition-[background-color,color,box-shadow,transform,opacity] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] active:scale-[0.97] select-none cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed disabled:active:scale-100 focus-visible:outline-[1.5px] focus-visible:outline-offset-[1.5px] focus-visible:outline-[var(--focus-ring)]';

  const variantClasses: Record<ButtonVariant, string> = {
    primary:
      'rounded-full bg-[var(--accent-solid-bg)] text-[var(--accent-solid-fg)] shadow-[0_1px_2px_rgba(0,0,0,0.12)] hover:bg-[var(--accent-solid-hover)]',
    secondary:
      'rounded-full bg-[var(--bg-surface-soft)] text-[var(--text-primary)] shadow-[0_0_0_0.5px_var(--border-hairline)] hover:bg-[var(--bg-active)] hover:shadow-[0_0_0_0.5px_var(--border-subtle)]',
    ghost:
      'rounded-lg bg-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]',
    icon:
      'rounded-lg bg-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]',
    circle:
      'rounded-full bg-[var(--accent-solid-bg)] text-[var(--accent-solid-fg)] shadow-[0_1px_3px_rgba(0,0,0,0.14)] hover:bg-[var(--accent-solid-hover)]',
  };

  const sizeClasses: Record<ButtonVariant, Record<ButtonSize, string>> = {
    primary: { sm: 'h-7 px-3 text-[12px]', md: 'h-8 px-4 text-[13px]' },
    secondary: { sm: 'h-7 px-3 text-[12px]', md: 'h-8 px-3.5 text-[13px]' },
    ghost: { sm: 'h-7 px-2 text-[12px]', md: 'h-8 px-2.5 text-[13px]' },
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
