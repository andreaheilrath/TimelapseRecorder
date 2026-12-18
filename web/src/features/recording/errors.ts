import type { FetchBaseQueryError } from "@reduxjs/toolkit/query";
import { toast } from "sonner";
import type { HttpValidationError } from "@/shared/api/generated";

export type FieldErrors = Record<string, string>;

/** The server's German text per refused field, from its 422. */
export function fieldErrors(error: unknown): FieldErrors {
  const { status, data } = error as FetchBaseQueryError;
  if (status !== 422) return {};
  const { detail = [] } = data as HttpValidationError;
  return Object.fromEntries(
    detail.map(({ loc, msg }) => [String(loc.at(-1)), msg]),
  );
}

/** What else went wrong, for a toast: the server's text if it sent one. */
export function failureText(error: unknown): string {
  const { data } = error as FetchBaseQueryError;
  const detail = (data as { detail?: unknown } | undefined)?.detail;
  return typeof detail === "string"
    ? detail
    : "Das hat nicht geklappt. Ist die Zeitmaschine erreichbar?";
}

/**
 * Waits for a form's request: true if it worked. Otherwise the server's
 * errors go to the fields, or into a toast when no field is to blame.
 */
export async function submitted(
  request: { unwrap(): Promise<unknown> },
  showAtFields: (errors: FieldErrors) => void,
): Promise<boolean> {
  try {
    await request.unwrap();
    return true;
  } catch (error) {
    const errors = fieldErrors(error);
    showAtFields(errors);
    if (Object.keys(errors).length === 0) toast.error(failureText(error));
    return false;
  }
}
