import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../source";
import { qk } from "./keys";

/** Shown on the sign-in form for any 401, so it never says which of the two was wrong. */
export const BAD_CREDENTIALS = "Email or password is incorrect.";

export function useAuthConfig() {
  return useQuery({ queryKey: qk.authConfig, queryFn: () => api.authConfig() });
}

/** The signed-in user. A 401 is an answer here ("not signed in"), so it is not retried. */
export function useMe() {
  return useQuery({ queryKey: qk.me, queryFn: () => api.me(), retry: false });
}

export function useSignIn() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      email,
      password,
      remember = false,
    }: {
      email: string;
      password: string;
      remember?: boolean;
    }) => api.login(email, password, remember),
    onSuccess: () => client.removeQueries({ queryKey: qk.me }),
  });
}

export function useVerifyTotp() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      mfaToken,
      code,
      remember = false,
    }: {
      mfaToken: string | null;
      code: string;
      remember?: boolean;
    }) => api.verifyTotp(mfaToken, code, remember),
    onSuccess: () => client.removeQueries({ queryKey: qk.me }),
  });
}

/** Ends the session and forgets every cached answer, so the next user sees nothing of it. */
export function useSignOut() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.logout(),
    onSettled: () => {
      client.clear();
    },
  });
}

export function useChangePassword() {
  return useMutation({
    mutationFn: ({ current, next }: { current: string; next: string }) =>
      api.changePassword(current, next),
  });
}

export function useTotpSetup() {
  return useMutation({ mutationFn: () => api.totpSetup() });
}

export function useTotpConfirm() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (code: string) => api.totpConfirm(code),
    onSuccess: () => client.invalidateQueries({ queryKey: qk.me }),
  });
}

export function useTotpDisable() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (code: string) => api.totpDisable(code),
    onSuccess: () => client.invalidateQueries({ queryKey: qk.me }),
  });
}

export function useAcceptInvite(token: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (account?: { password: string; display_name: string | null }) =>
      api.acceptInvite(token, account),
    onSuccess: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: qk.me }),
        client.invalidateQueries({ queryKey: qk.orgs }),
      ]),
  });
}

export function useRequestPasswordReset() {
  return useMutation({ mutationFn: (email: string) => api.requestPasswordReset(email) });
}

/** Checks a reset link once, so an invalid or expired one shows before anyone types. */
export function useCheckPasswordReset(token: string | null) {
  return useQuery({
    queryKey: ["password-reset-check"],
    queryFn: async () => {
      await api.checkPasswordReset(token ?? "");
      return true;
    },
    enabled: Boolean(token),
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
  });
}

export function useConfirmPasswordReset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ token, password }: { token: string; password: string }) =>
      api.confirmPasswordReset(token, password),
    onSuccess: () => client.removeQueries({ queryKey: qk.me }),
  });
}
