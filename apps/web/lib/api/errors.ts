import type { Problem } from "./types";

/** An HTTP error from the API, carrying the RFC 9457 problem document. */
export class ApiError extends Error {
  readonly status: number;
  readonly problem: Problem;

  /** The machine-readable reason, when the server gave one. */
  get code(): string | undefined {
    return this.problem.code;
  }

  constructor(problem: Problem) {
    super(problem.detail ?? problem.title);
    this.name = "ApiError";
    this.status = problem.status;
    this.problem = problem;
  }
}

/** Raised for screens whose endpoints the server does not serve yet. */
export class ApiNotWiredError extends Error {
  constructor(operation: string) {
    super(
      `This Stackweight server does not serve ${operation} yet. Scans, estimates, scenarios and definitions arrive with the scan pipeline. To work on these screens, run the web app with NEXT_PUBLIC_STACKWEIGHT_MOCK=1.`,
    );
    this.name = "ApiNotWiredError";
  }
}

/** A sentence to show a person for any error a query or mutation can raise. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError || error instanceof ApiNotWiredError) return error.message;
  return "Something went wrong. Reload the page and try again.";
}
