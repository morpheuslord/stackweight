"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { useChangePassword } from "@/lib/api/hooks/auth";

const MIN = 12;

type Errors = Partial<Record<"current" | "next" | "confirm", string>>;

/** Changes the password. The server signs out every other session of the account. */
export function PasswordForm() {
  const change = useChangePassword();
  const [values, setValues] = useState({ current: "", next: "", confirm: "" });
  const [errors, setErrors] = useState<Errors>({});
  const [done, setDone] = useState(false);

  const field = (key: keyof typeof values, label: string, autoComplete: string, hint?: string) => (
    <Field label={label} hint={hint} error={errors[key]}>
      {({ id, describedBy, invalid }) => (
        <Input
          id={id}
          type="password"
          value={values[key]}
          autoComplete={autoComplete}
          aria-describedby={describedBy}
          aria-invalid={invalid}
          onChange={(e) => {
            setValues((v) => ({ ...v, [key]: e.target.value }));
            setErrors({});
            setDone(false);
          }}
        />
      )}
    </Field>
  );

  return (
    <form
      noValidate
      className="flex max-w-[420px] flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        const next: Errors = {};
        if (!values.current) next.current = "Enter your current password.";
        if (values.next.length < MIN) next.next = `Use at least ${String(MIN)} characters.`;
        else if (values.next !== values.confirm) next.confirm = "The two new passwords differ.";
        if (Object.keys(next).length) {
          setErrors(next);
          return;
        }
        change.mutate(
          { current: values.current, next: values.next },
          {
            onSuccess: () => {
              setValues({ current: "", next: "", confirm: "" });
              setDone(true);
            },
            onError: (err) => {
              if (err instanceof ApiError && err.status === 401) {
                setErrors({ current: "The current password is not correct." });
              } else {
                setErrors({ next: errorMessage(err) });
              }
            },
          },
        );
      }}
    >
      {field("current", "Current password", "current-password")}
      {field(
        "next",
        "New password",
        "new-password",
        `At least ${String(MIN)} characters. A few unrelated words work well.`,
      )}
      {field("confirm", "New password again", "new-password")}
      <div className="flex items-center gap-3">
        <Button type="submit" variant="primary" pending={change.isPending}>
          Change password
        </Button>
        <p role="status" className="text-caption text-band-low">
          {done ? "Password changed. Your other sessions were signed out." : ""}
        </p>
      </div>
    </form>
  );
}
