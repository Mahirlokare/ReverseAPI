import { cn } from '../../lib/utils'

interface BadgeProps {
  className?: string
  variant?: 'default' | 'secondary' | 'destructive' | 'outline' | 'success' | 'warning' | 'info'
  children: React.ReactNode
}

export function Badge({ className, variant = 'default', children }: BadgeProps) {
  const variants = {
    default: 'bg-primary/15 text-primary ring-1 ring-inset ring-primary/30',
    secondary: 'bg-secondary text-secondary-foreground ring-1 ring-inset ring-border',
    destructive: 'bg-rose-500/15 text-rose-600 dark:text-rose-400 ring-1 ring-inset ring-rose-500/30',
    outline: 'text-foreground/90 border border-border bg-transparent',
    success: 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 ring-1 ring-inset ring-emerald-500/30',
    warning: 'bg-amber-500/15 text-amber-600 dark:text-amber-400 ring-1 ring-inset ring-amber-500/30',
    info: 'bg-sky-500/15 text-sky-600 dark:text-sky-400 ring-1 ring-inset ring-sky-500/30',
  }

  return (
    <span
      className={cn(
        'inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold tracking-wide transition-colors whitespace-nowrap',
        variants[variant],
        className
      )}
    >
      {children}
    </span>
  )
}
