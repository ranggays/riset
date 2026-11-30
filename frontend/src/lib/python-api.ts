type PythonErrorBody = { detail?: string | { message?: string }; message?: string };

const baseUrl = process.env.PY_URL?.replace(/\/$/, "");

export class PythonServiceError extends Error {}

export async function postPython<T>(path: string, body: unknown): Promise<T> {
  if (!baseUrl) throw new PythonServiceError("PY_URL is not configured");

  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(80_000),
      cache: "no-store",
    });
  } catch (error) {
    throw new PythonServiceError(error instanceof Error ? error.message : "Python service request failed");
  }

  if (!response.ok) {
    const errorBody = (await response.json().catch(() => ({}))) as PythonErrorBody;
    const detail = typeof errorBody.detail === "string"
      ? errorBody.detail
      : errorBody.detail?.message ?? errorBody.message;
    throw new PythonServiceError(detail || `Python service returned ${response.status}`);
  }

  return (await response.json()) as T;
}
