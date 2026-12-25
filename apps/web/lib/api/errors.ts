import type { Problem, Scenario } from "./types";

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

/** Ask once more after a hiccup, but take a refusal such as 403 or 409 as the answer it is. */
export function askAgain(failures: number, error: Error): boolean {
  if (error instanceof ApiError && error.status < 500 && ![408, 429].includes(error.status))
    return false;
  return failures < 1;
}

/**
 * A scenario save refused with 409 because someone else saved it first. `current` is the
 * scenario as the server holds it now, so the person can keep theirs or overwrite it.
 */
export class ScenarioConflictError extends ApiError {
  readonly current: Scenario;

  constructor(problem: Problem, current: Scenario) {
    super(problem);
    this.name = "ScenarioConflictError";
    this.current = current;
  }
}

/** Raised for screens whose endpoints the server does not serve yet. */
export class ApiNotWiredError extends Error {
  constructor(operation: string) {
    super(
      `This Stackweight server does not serve ${operation} yet. To work on this screen with sample data, run the web app with NEXT_PUBLIC_STACKWEIGHT_MOCK=1.`,
    );
    this.name = "ApiNotWiredError";
  }
}

/** A sentence to show a person for any error a query or mutation can raise. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError || error instanceof ApiNotWiredError) return error.message;
  return "Something went wrong. Reload the page and try again.";
}
