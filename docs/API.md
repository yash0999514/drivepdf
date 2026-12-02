# Local API

Prefix `/api/v1`. Create an account with `POST /auth/signup` or sign in with `POST /auth/login`. Both return an HttpOnly session cookie (`drivepdf_session`). All state-changing requests need the `X-DrivePDF: 1` header and a matching origin when an Origin header is present. Errors include a `detail` field. API clients can inspect the schema at `/openapi.json`.

| Method | Route | Result |
| --- | --- | --- |
| GET | /health | Storage availability and queue mode |
| POST | /auth/signup, /auth/login, /auth/logout | Create an account, sign in, or sign out |
| GET | /auth/me | Return the signed-in user |
| GET, DELETE | /workspace | Workspace state for the signed-in user, or delete the account and its files |
| POST | /documents | Multipart upload under the field name file |
| POST | /documents/create | Create a paginated PDF from title, body and template |
| PATCH, DELETE | /documents/{id} | Rename or remove |
| GET | /documents/{id}/preview, /spans, /download | Actual rendered page, spans/coordinates or original bytes; add version and page query parameters where relevant |
| GET | /documents/{id}/versions | Version list and active ID |
| POST | /documents/{id}/restore/{version} | Switch active version |
| POST | /documents/{id}/protect | Temporary password-protected PDF download |
| POST | /chat | Proposed steps or passages with document/version/page citations |
| POST | /workflows | Save a reusable step list |
| POST | /jobs | Validate, enqueue and return job ID |
| GET | /jobs/{id}, /events | Current job state or SSE event stream |
| GET | /jobs/{id}/preview, /download | Candidate page PNG or output bytes |
| POST | /jobs/{id}/approve, /cancel | Commit candidate or cancel/discard |

## Example request body for POST /jobs

```json
{
  "request_id": "a-new-unique-request-id",
  "files": [{"id": "document-id-from-upload", "version": "its-current-version-id"}],
  "steps": [
    {"op":"extract","args":{"pages":"1-2"}},
    {"op":"compress","args":{"preset":"balanced","kb":200}}
  ]
}
```

Replace the placeholder IDs with values returned by GET /workspace. Reusing a request ID for the same account returns its first job. Use a new ID to run a new plan. UI and API page numbers start at 1. A review response contains measured sizes and processing findings. The application checks version ownership and freshness again when committing edits.
