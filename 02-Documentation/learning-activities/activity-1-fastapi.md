# Activity 1 – FastAPI
Video: https://www.youtube.com/watch?v=tLKKmouUams (00:00–46:58). **Video viewing: pending, the learner watches it.** The notes below come from building the service, not from the video.

**Key points (from the implementation)**
- Path and query parameters identify or filter a resource; the request body carries structured input. FastAPI reads all of them from type hints.
- Pydantic models validate input (422 with a clear message), document the API (OpenAPI) and shape the response (`response_model`).
- `async def` lets one worker serve other requests while one waits for the model. Blocking work (local embedding search) runs in `asyncio.to_thread`.
- Dependencies (`Depends(require_client)`) keep authentication and rate limiting out of endpoint code; lifespan builds the index once.

| Practical output | Where | Evidence |
|---|---|---|
| FastAPI app, async `POST /ask`, `GET /health` | `app/main.py` | 02, 03, 24, 26 |
| Pydantic models | `app/schemas.py` (`AskRequest`, `AskResponse`, `ErrorResponse`, `HealthResponse`) | tests/test_api.py (18 cases) |
| Swagger test | `/docs` | 01, 02, 03 |

**Exercise for the learner:** send `{"question": "hi"}` in Swagger and explain which model rule returns 422. (Path/query parameters are not needed by this API; try adding
`GET /policies/{policy_id}?section=` in a scratch copy.)
