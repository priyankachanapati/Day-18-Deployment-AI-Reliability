# Activity 2 – Docker
Video: https://www.youtube.com/watch?v=pg19Z8LL06w (21:36–32:02 and 49:09–1:02:39). **Video viewing: pending, the learner watches it.** Notes come from the implementation.

**Key points**
- Order layers from rarely to often changed: `pyproject.toml` + `uv.lock` → `uv sync --frozen` → vendor → app. A code change then reuses the dependency layer.
- Multi-stage: build tools stay in the first stage; the runtime stage copies only `.venv` and code.
- `EXPOSE` documents; `-p host:container` publishes. Configuration comes from `env_file` at run time, never `ENV` secrets.
- `CMD` in exec form lets Uvicorn receive SIGTERM and shut down gracefully.

| Practical output | Where | Evidence |
|---|---|---|
| Dockerfile: `python:3.12-slim`, `uv sync`, Uvicorn CMD, non-root, HEALTHCHECK | `Dockerfile` | 10 |
| Env configuration, port mapping, hardening | `compose.yaml` | 11, 23 |
| `/health` and `/ask` in the container | – | 24, 26, 28 |
| Clean clone → Compose | `scripts/clean_clone_check.sh` | 20, 22, 28 |

**Exercise for the learner:** change one line in `app/`, rebuild, and list which layers say CACHED.
