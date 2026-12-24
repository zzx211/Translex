import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { Loader2 } from "lucide-react";
import { cn } from "../../lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-[7px] border text-[13px] font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:border-accent focus-visible:shadow-focus disabled:pointer-events-none disabled:opacity-45 select-none",
  {
    variants: {
      variant: {
        default: "bg-primary text-on-primary hover:bg-primary-hover border-primary",
        secondary: "bg-surface-subtle text-ink hover:bg-surface-hover border-transparent",
        outline: "bg-surface text-ink border-border-strong hover:bg-surface-subtle hover:border-accent-border",
        ghost: "text-secondary hover:bg-surface-subtle hover:text-ink border-transparent",
        danger: "bg-primary text-on-primary hover:bg-primary-hover border-primary",
        "danger-outline": "bg-surface text-ink border-border-strong hover:bg-surface-subtle",
        link: "text-accent underline underline-offset-4 hover:text-accent-hover border-transparent px-0",
      },
      size: {
        xs: "h-7 px-2.5 text-xs rounded-[6px]",
        sm: "h-8 px-3 text-xs rounded-[6px]",
        md: "h-9 px-3.5 text-[13px]",
        lg: "h-10 px-5 text-sm",
        icon: "h-8 w-8 p-0",
        "icon-sm": "h-7 w-7 p-0 rounded-[6px]",
      },
    },
    defaultVariants: {
      variant: "outline",
      size: "md",
    },
  }
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  loading?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, loading, children, disabled, ...props }, ref) => (
    <button
      ref={ref}
      className={cn(buttonVariants({ variant, size }), className)}
      disabled={disabled || loading}
      {...props}
    >
      {loading && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
      {children}
    </button>
  )
);
Button.displayName = "Button";

export { buttonVariants };
