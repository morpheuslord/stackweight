import type { Problem } from "./types";

/** An HTTP error from the API, carrying the RFC 9457 problem document. */
export class ApiError extends Error {
  readonly status: number;
  readonly problem: Problem;

  constructor(problem: Problem) {
    super(problem.detail ?? problem.title);
    this.name = "ApiError";
    this.status = problem.status;
    this.problem = problem;
  }
}

/** Raised by every query when mock mode is off: the generated API client is not wired yet. */
export class ApiNotWiredError extends Error {
  constructor(operation: string) {
    super(
      `The web app is not connected to a Stackweight server yet (${operation}). Set NEXT_PUBLIC_STACKWEIGHT_MOCK=1 to use fixture data.`,
    );
    this.name = "ApiNotWiredError";
  }
}
