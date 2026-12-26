import { QueryCache, QueryClient } from "@tanstack/react-query";
import { ApiError, askAgain } from "@/lib/api/errors";
import { qk } from "@/lib/api/hooks/keys";

/** The app's query client. */
export function createQueryClient(): QueryClient {
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      // An organisation can start to require two-step sign-in while a page is open. Ask again
      // who is signed in, and SessionGate leads to the page where it is set up.
      onError: (error) => {
        if (error instanceof ApiError && error.problem.code === "mfa_enrolment_required") {
          void client.invalidateQueries({ queryKey: qk.me });
        }
      },
    }),
    defaultOptions: { queries: { retry: askAgain, refetchOnWindowFocus: false } },
  });
  return client;
}
