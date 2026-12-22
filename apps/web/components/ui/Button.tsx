import { forwardRef, type ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

type Variant = "primary" | "secondary" | "ghost" | "danger";
type Size = "sm" | "md" | "lg";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  pending?: boolean;
  /** A square button that holds only an icon; give it an aria-label. */
  icon?: boolean;
}

const VARIANT: Record<Variant, string> = {
  primary: "primary",
  secondary: "",
  ghost: "ghost",
  danger: "danger",
};

/**
 * Text starts with a verb ("Create key"). Primary is ink: black on light, white on dark.
 * `pending` keeps the label, shows a spinner and disables the button.
 */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = "secondary",
    size = "md",
    pending = false,
    icon = false,
    className,
    disabled,
    children,
    type = "button",
    ...rest
  },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      disabled={disabled ?? pending}
      aria-busy={pending || undefined}
      className={cn(
        "btn",
        VARIANT[variant],
        size === "sm" && "sm",
        size === "lg" && "lg",
        icon && "icon",
        className,
      )}
      {...rest}
    >
      {pending ? (
        <span
          aria-hidden
          className="size-3 animate-spin rounded-full border-2 border-current border-r-transparent"
        />
      ) : null}
      {children}
    </button>
  );
});
