import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "../source";
import { qk } from "./keys";

export function useAuthConfig() {
  return useQuery({ queryKey: qk.authConfig, queryFn: () => api.authConfig() });
}

export function useMe() {
  return useQuery({ queryKey: qk.me, queryFn: () => api.me() });
}

export function useSignIn() {
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) =>
      api.login(email, password),
  });
}

export function useVerifyTotp() {
  return useMutation({
    mutationFn: ({ challenge, code }: { challenge: string; code: string }) =>
      api.verifyTotp(challenge, code),
  });
}
