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
    mutationFn: ({ email, password }: { email: string; password: string }) =>
      api.login(email, password),
    onSuccess: () => client.removeQueries({ queryKey: qk.me }),
  });
}

export function useVerifyTotp() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ mfaToken, code }: { mfaToken: string | null; code: string }) =>
      api.verifyTotp(mfaToken, code),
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
