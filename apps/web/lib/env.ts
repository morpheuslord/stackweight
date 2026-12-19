/**
 * Mock mode. The server is not wired to the web app yet, so every query is answered from
 * fixtures in lib/mocks when NEXT_PUBLIC_STACKWEIGHT_MOCK=1. With the flag unset, queries
 * fail with ApiNotWiredError instead of pretending to reach a server.
 */
export const MOCK_MODE = process.env.NEXT_PUBLIC_STACKWEIGHT_MOCK === "1";
