# Python AI backend

Run the HTTP API from this directory with `uvicorn main:app --host 0.0.0.0 --port 8000`.
The Next.js server should set `PY_URL` to the reachable base URL, without a path suffix.

## App endpoints

- `POST /api/v1/chat` accepts snake-case chat context and returns the PRAL response, references, and usage metadata.
- `POST /api/v1/documents/process` downloads and indexes a PDF, then returns the generated article summary and indexed document IDs.
- `POST /api/v1/graph/edges` generates graph relations for the supplied nodes.
- `POST /api/v1/documents/chunks/delete` removes indexed chunk IDs when the frontend must roll back a failed upload.
- `POST /api/v1/suggestions/followup` generates follow-up suggestions.

MCP remains available as an optional tool transport. The MCP handlers and REST routes call the same service functions; the frontend uses REST JSON.

## Configuration

Set a valid `OPENAI_API_KEY`, `SUPABASE_URL`, and `SUPABASE_SERVICE_KEY` in the backend environment before starting the API. `GOOGLE_API_KEY` is accepted as a temporary legacy fallback for `OPENAI_API_KEY`. Keep credentials in the backend environment and set `PY_URL` in the Next.js server environment.
