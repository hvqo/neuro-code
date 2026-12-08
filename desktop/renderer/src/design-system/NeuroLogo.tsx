import type { SVGProps } from 'react';

/** Minimal monochrome geometric brand mark for Neuro Code. */
export function NeuroLogo({ className = 'w-5 h-5', ...props }: SVGProps<SVGSVGElement>) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
      {...props}
    >
      <rect x="3.5" y="3.5" width="17" height="17" rx="5" />
      <path d="M8.5 15.5V8.5L15.5 15.5V8.5" />
    </svg>
  );
}
