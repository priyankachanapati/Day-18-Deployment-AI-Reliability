# Day 18 – AI10 Deployment & AI Reliability Engineering

**Date assigned:** 2026-11-29
**Status:** Completed - Pending Review (not submitted)

## 1. Learning objectives
1. Deploy AI services using FastAPI and Docker.  2. Engineer reliability through retries, fallbacks, rate limits and timeouts.  3. Understand the complete LLMOps lifecycle.

## 2. Evaluation criteria
Lab rubric (1–5): deployment reproducibility, reliability controls, CI gates including evaluations, runbook, security. Pass: average ≥ 3.5 and no criterion < 3. Knowledge check ≥ 80 % (learner).

## 3. Decisions (approved by the user on 2026-11-29)
Colima as Docker runtime; new private repository; fallback provider Google Gemini (primary Groq `openai/gpt-oss-120b`); reuse of the Day 12/13 RAG assistant, Day 16 question set and Day 17 telemetry as hash-verified copies.

## 4. Task checklist
- [x] Service, reliability controls, streaming, configuration, authentication
- [x] Docker, Compose, clean-clone check (local deployment; no cloud deployment)
- [x] Tests (60 functions = 81 cases), evaluations, CI green on main and red on a deliberate regression
- [x] Observability, runbook, rollback drill
- [x] Learning activities 1–4 outputs (videos: learner)
- [x] Evidence, GitHub, Google Doc
- [ ] Learner: videos, reviewer access, knowledge check, LMS submission

## 5. Original assignment text (unchanged)

> # DAY 18 – MASTER EXECUTION PROMPT
> ## AI10: Deployment & AI Reliability Engineering
>
> You are responsible for completing **Day 18 of my AI Engineering Training Program** end to end.
>
> Your task is to inspect the existing training workspace, understand the official Day 18 requirements, implement the production-ready AI service, validate every requirement, capture genuine evidence, push the completed work to GitHub, and create the final professional Google Doc in my Google Drive.
>
> Work autonomously wherever possible. Do not stop after creating a plan or explaining what needs to be done. Implement, execute, test, verify, document, and report.
>
> ---
>
> # 1. TRAINING CONTEXT
>
> **Module:** AI10 – Deployment & AI Reliability Engineering  
> **Day:** 18  
> **Week:** 4
>
> ### Learning objectives
>
> 1. Deploy AI services using FastAPI and Docker.
> 2. Engineer reliability through retries, fallbacks, rate limits, and timeouts.
> 3. Understand the complete LLMOps lifecycle.
>
> ### Day 18 passing requirements
>
> - Lab rubric average: at least 3.5/5.
> - No individual rubric criterion below 3/5.
> - Knowledge check quiz: at least 80%.
>
> Do not claim that the quiz has been completed unless I actually complete it.
>
> # 2. INITIAL INSPECTION – MANDATORY
>
> Before modifying anything, inspect the training workspace.
>
> Read:
>
> - `CLAUDE.md`
> - `NEXT_SESSION_HANDOFF.md`
> - `MASTER_INSTRUCTIONS.md`
> - `DAILY_PROGRESS.md`, if present.
> - All relevant Day 15, Day 16 and Day 17 documentation and implementation files.
>
> Inspect the existing GitHub repository structure and the current Day 17 implementation.
>
> Pay particular attention to:
>
> - Day 15 MCP helpdesk server and agent.
> - Day 17 FastAPI-compatible or agent service components, if any.
> - Existing evaluation harnesses.
> - Existing observability and tracing implementation.
> - Existing authentication, configuration, and environment-variable patterns.
> - Existing GitHub Actions workflows.
> - Existing tests and project conventions.
>
> ### Important rules
>
> 1. Reuse reliable components where appropriate.
> 2. Do not overwrite or damage previous days' work.
> 3. Do not modify Day 15, 16 or 17 deliverables unnecessarily.
> 4. Keep Day 18 isolated in its own folder.
> 5. Do not introduce unnecessary dependencies or duplicate existing implementations.
> 6. Record the initial Git status and existing project structure.
> 7. Identify the correct project and integration strategy before implementation.
>
> If a required capability already exists, verify it and document how it is reused.
>
> # 3. MAIN PROJECT – PRODUCTION-READY AI SERVICE
>
> Build the Day 18 practical lab:
>
> **Lab: Production-Ready AI Service**
>
> Required tools:
>
> - FastAPI
> - Docker
> - GitHub Actions
> - Observability tool
> - Existing LLM provider integration
> - Automated tests and evaluations
>
> The objective is to harden and deploy the existing AI assistant.
>
> The final service must be reproducible from a clean Git clone.
>
> ## 3.1 FastAPI application
>
> Create or extend a FastAPI application.
>
> Implement:
>
> ### POST /ask
>
> - Accept a Pydantic request model.
> - Validate incoming user questions.
> - Return a structured Pydantic response model.
> - Make the endpoint asynchronous.
> - Integrate with the existing RAG/helpdesk assistant rather than returning hardcoded responses.
> - Handle invalid input and provider failures gracefully.
> - Include useful response metadata where appropriate.
>
> ### GET /health
>
> Return a structured health response.
>
> Include:
>
> - Application status.
> - Version.
> - Relevant dependency/provider status where safely available.
>
> Do not expose API keys, internal secrets, or sensitive configuration.
>
> ### GET /docs
>
> Ensure Swagger UI works and can be used to test `/ask`.
>
> ### Streaming endpoint
>
> Implement a streaming endpoint, preferably:
>
> `POST /ask/stream`
>
> Requirements:
>
> - Stream generated response chunks.
> - Handle client disconnects.
> - Handle provider failures without crashing the application.
> - Use an appropriate streaming response format.
> - Document the streaming protocol.
> - Test streaming behavior.
>
> Do not pretend that a normal non-streaming response is a streaming implementation.
>
> ## 3.2 Configuration management
>
> Implement environment-based configuration.
>
> Requirements:
>
> - Use environment variables for API keys and configuration.
> - Provide a safe `.env.example`.
> - Validate required configuration.
> - Never hardcode secrets.
> - Never bake API keys into Docker images.
> - Ensure `.env` and secret files are ignored by Git.
> - Document configuration clearly.
>
> Use the existing provider and model configuration where practical.
>
> ## 3.3 Authentication
>
> Implement authentication for protected AI endpoints.
>
> Requirements:
>
> - Protect `/ask` and streaming endpoints.
> - Use a secure configurable API-key authentication mechanism or an appropriate existing authentication system.
> - Read credentials from environment variables.
> - Return correct HTTP status codes for missing and invalid credentials.
> - Avoid logging credentials.
> - Document how to configure and test authentication.
>
> Keep health-check access available without exposing sensitive information.
>
> ## 3.4 Rate limiting
>
> Implement per-user or per-client rate limiting.
>
> Requirements:
>
> - Configurable request limits.
> - Appropriate HTTP 429 responses.
> - Clear error messages.
> - Respect client identity without trusting arbitrary forwarded headers.
> - Include tests for rate-limit enforcement.
>
> If a distributed rate-limit store is not available, implement a clearly documented local-development strategy and explain its limitations.
>
> ## 3.5 Timeouts
>
> Implement:
>
> - LLM provider request timeouts.
> - Overall request timeouts where appropriate.
> - Tool execution timeouts.
> - Graceful timeout responses.
>
> A slow provider must not leave requests hanging indefinitely.
>
> ## 3.6 Retry strategy
>
> Implement retry handling for transient LLM API failures.
>
> Requirements:
>
> - Exponential backoff.
> - Random jitter.
> - Bounded retry attempts.
> - Configurable maximum delay.
> - Retry only appropriate transient failures such as HTTP 429 and selected 5xx responses.
> - Respect `Retry-After` when applicable.
> - Do not retry non-retryable validation or authentication failures.
> - Log retry attempts without exposing secrets.
>
> Use Tenacity or a well-tested custom implementation.
>
> Create tests that simulate provider failures and verify retry behavior.
>
> ## 3.7 Provider/model fallback
>
> Implement a fallback provider or model.
>
> Requirements:
>
> - Primary provider/model.
> - Secondary provider/model.
> - Controlled fallback on eligible failures.
> - Clear logging of fallback events.
> - Avoid uncontrolled retry/fallback loops.
> - Ensure both providers use compatible request/response handling.
>
> Keep the fallback configurable through environment variables.
>
> If a secondary provider cannot be configured because credentials are unavailable, implement the abstraction and tests using mocked providers. Clearly document what requires a real credential.
>
> ## 3.8 Circuit breaker
>
> Implement a circuit breaker for repeated provider failures.
>
> Required states:
>
> - CLOSED
> - OPEN
> - HALF_OPEN
>
> Requirements:
>
> - Configurable failure threshold.
> - Configurable recovery timeout.
> - Controlled recovery attempts.
> - Tests covering state transitions.
> - Prevent repeated requests to an unhealthy provider.
>
> ## 3.9 Graceful degradation
>
> When the primary and fallback providers fail:
>
> - Return a clear, user-friendly service-unavailable response.
> - Do not expose stack traces or provider credentials.
> - Preserve useful request IDs for troubleshooting.
> - Log the underlying error securely.
> - Do not fabricate an AI answer.
>
> ---
>
> # 4. DOCKER DEPLOYMENT
>
> Create a production-conscious Docker setup.
>
> Required:
>
> - Dockerfile using a Python slim base image.
> - Dependency installation using `uv sync`, following the existing project structure.
> - Appropriate Uvicorn startup command.
> - Docker image build.
> - Port 8000 exposed.
> - Environment-based configuration.
> - `.dockerignore`.
> - Health check.
> - Non-root user where practical.
> - No secrets embedded in the image.
>
> Create a `docker-compose.yml` or `compose.yaml`.
>
> It must support:
>
> - Application startup.
> - Port binding.
> - Environment configuration.
> - Health checks.
> - Persistent storage only where required.
>
> ### Required validation
>
> Verify all of the following:
>
> 1. Docker image builds successfully.
> 2. Container starts successfully.
> 3. `/health` responds.
> 4. Authenticated `/ask` works.
> 5. Streaming endpoint works.
> 6. Invalid credentials are rejected.
> 7. Rate limiting works.
> 8. Provider failure is handled gracefully.
> 9. Application can be started using Docker Compose.
>
> Most importantly:
>
> **Verify that the project runs from a clean Git clone using the documented Compose command.**
>
> Do not claim clean-clone reproducibility without actually testing it.
>
> ---
>
> # 5. OBSERVABILITY AND LOGGING
>
> Integrate the existing observability approach where practical.
>
> Use the existing Day 17 tracing infrastructure if it is suitable.
>
> Capture relevant information:
>
> - Request ID.
> - Endpoint.
> - Request duration.
> - HTTP status.
> - Provider/model selected.
> - Token usage when available.
> - Estimated cost when available.
> - Retry attempts.
> - Fallback events.
> - Circuit-breaker state.
> - Rate-limit events.
> - Timeout events.
> - Error categories.
>
> Requirements:
>
> - Structured logging.
> - Correlation/request IDs.
> - Trace propagation where appropriate.
> - No secrets or sensitive user data in logs.
> - Useful error diagnostics.
>
> If Phoenix/OpenTelemetry is reused, document the instrumentation and how to inspect traces.
>
> Do not introduce a second observability stack without a clear reason.
>
> ---
>
> # 6. GITHUB ACTIONS – CI PIPELINE
>
> Create or extend the Day 18 GitHub Actions workflow.
>
> The pipeline must include:
>
> 1. Dependency installation.
> 2. Linting.
> 3. Unit tests.
> 4. Integration tests using mocked external providers where appropriate.
> 5. Reliability tests.
> 6. Evaluation suite.
> 7. Docker image build.
>
> ### CI quality gates
>
> The workflow must fail when:
>
> - Tests fail.
> - Linting fails.
> - Evaluation thresholds are violated.
> - Docker image build fails.
>
> Do not require real API keys for ordinary CI tests.
>
> Use mocks or deterministic fixtures for external provider behavior.
>
> Include meaningful evaluation scenarios for:
>
> - Correct answer behavior.
> - Tool or RAG integration.
> - Provider failures.
> - Retry behavior.
> - Fallback behavior.
> - Graceful degradation.
> - Authentication and security.
> - Rate limiting.
>
> Set explicit evaluation thresholds and explain them in the documentation.
>
> Run the workflow and verify the actual GitHub Actions result.
>
> A locally passing test suite is not proof that the remote GitHub Actions workflow passed.
>
> ---
>
> # 7. RUNBOOK
>
> Create a practical production operations runbook.
>
> Include:
>
> ## 7.1 Service startup
>
> - Environment setup.
> - Docker build.
> - Docker Compose startup.
> - Health-check verification.
>
> ## 7.2 Monitoring and alerts
>
> Define recommended alerts for:
>
> - Elevated error rate.
> - HTTP 429 spikes.
> - Provider 5xx errors.
> - Increased p95 latency.
> - Increased cost per request.
> - Circuit breaker opening.
> - Repeated fallback events.
> - Failed health checks.
>
> Include suggested thresholds and explain that they are initial operational thresholds, not measured production SLOs unless actual production evidence exists.
>
> ## 7.3 Incident response
>
> Provide troubleshooting procedures for:
>
> - Primary provider outage.
> - Secondary provider outage.
> - Rate-limit exhaustion.
> - Increased latency.
> - Container crash.
> - Authentication failure.
> - Unexpected cost increase.
>
> ## 7.4 Rollback
>
> Document:
>
> - Application rollback.
> - Docker image rollback.
> - Prompt-version rollback.
> - Model/provider configuration rollback.
> - Recovery verification.
>
> Prompt and model versions should be explicitly versioned or configurable.
>
> Explain how to revert to a known-good version safely.
>
> ## 7.5 Security
>
> Include:
>
> - Secret management.
> - API authentication.
> - Rate limiting.
> - Logging hygiene.
> - Container security.
> - Dependency management.
> - Safe error handling.
>
> ---
>
> # 8. REQUIRED LEARNING ACTIVITIES
>
> The official Day 18 tasks also include four learning activities. Create a clearly organized `learning-activities` section or folder and save the practical outputs.
>
> Do not falsely claim to have watched videos.
>
> For video activities, prepare concise technical notes and practical exercises. I will watch the assigned video sections myself. Record video completion separately from implementation completion.
>
> ## Activity 1 – FastAPI
>
> Video:
> https://www.youtube.com/watch?v=tLKKmouUams
>
> Assigned section: 00:00–46:58.
>
> Learning objective:
> Build FastAPI services using path/query parameters and Pydantic request/response models.
>
> Practical output:
>
> - FastAPI application.
> - `POST /ask`.
> - Pydantic request and response models.
> - `GET /health`.
> - Async endpoint.
> - Swagger UI test evidence.
>
> ## Activity 2 – Docker
>
> Video:
> https://www.youtube.com/watch?v=pg19Z8LL06w
>
> Assigned sections:
>
> - 21:36–32:02.
> - 49:09–1:02:39.
>
> Practical output:
>
> - Dockerfile.
> - Python slim base image.
> - `uv sync`.
> - Uvicorn CMD.
> - Environment variable configuration.
> - Docker image build.
> - Container run with port mapping.
> - `/ask` and `/health` verification.
>
> ## Activity 3 – Reliability Engineering
>
> Video:
> https://www.youtube.com/watch?v=VWKD7LS39uk
>
> Assigned section: First 15 minutes.
>
> Practical output:
>
> - Exponential backoff.
> - Jitter.
> - Simulated HTTP 429.
> - Retry logging.
> - Provider fallback.
> - Circuit breaker.
> - Per-user rate limit.
> - Chaos test simulating provider HTTP 500 failures.
>
> ## Activity 4 – LLMOps Lifecycle
>
> Video:
> https://www.youtube.com/watch?v=cvPEiPt7HXo
>
> Assigned section: First 12 minutes.
>
> Practical output:
>
> Create an LLMOps lifecycle mapping for the capstone AI application.
>
> Cover:
>
> 1. Data.
> 2. Prompt/model versions.
> 3. Evaluation.
> 4. Deployment.
> 5. Monitoring.
> 6. Feedback.
>
> For each stage, identify the tool, process, and responsible owner/role.
>
> Include a lifecycle diagram in the final documentation.
>
> ---
>
> # 9. TESTING AND VERIFICATION
>
> Testing is mandatory.
>
> Create comprehensive tests covering:
>
> ### API tests
> - Health check.
> - Valid request.
> - Invalid request.
> - Missing authentication.
> - Invalid authentication.
> - Streaming response.
> - Timeout handling.
>
> ### Reliability tests
> - HTTP 429.
> - HTTP 500.
> - Exponential backoff.
> - Jitter behavior.
> - Retry exhaustion.
> - Provider fallback.
> - Circuit breaker state transitions.
> - Graceful degradation.
> - Rate limiting.
>
> ### Deployment tests
> - Docker image build.
> - Container startup.
> - Health check.
> - Compose startup.
> - Environment configuration.
> - Clean-clone startup.
>
> ### CI tests
> - Workflow execution.
> - Evaluation threshold enforcement.
> - Docker build stage.
>
> ### Final verification
>
> Run all relevant commands and record actual outputs.
>
> Do not:
>
> - Hide failed tests.
> - Reduce thresholds just to achieve a green result.
> - Mark untested requirements as completed.
> - Use fabricated screenshots.
> - Claim a cloud deployment if only local deployment was performed.
>
> If a requirement cannot be completed, explain the blocker and implement the best valid alternative without misrepresenting the result.
>
> ---
>
> # 10. EVIDENCE AND SCREENSHOTS
>
> Capture genuine screenshots from actual application execution.
>
> Screenshots should demonstrate:
>
> 1. FastAPI Swagger UI.
> 2. Successful health check.
> 3. Successful authenticated AI request.
> 4. Streaming endpoint output.
> 5. Authentication failure.
> 6. Rate-limit enforcement.
> 7. Retry behavior.
> 8. Provider fallback.
> 9. Circuit breaker behavior.
> 10. Graceful degradation.
> 11. Docker image build.
> 12. Running Docker container.
> 13. Docker Compose startup.
> 14. GitHub Actions successful execution.
> 15. Evaluation results.
> 16. Observability dashboard/traces.
> 17. Runbook and lifecycle diagram where appropriate.
>
> Save screenshots in a dedicated evidence folder.
>
> Use meaningful filenames and maintain an evidence index.
>
> Every screenshot must correspond to a real execution.
>
> If a screenshot cannot be captured, state why. Do not substitute a mock screenshot.
>
> ---
>
> # 11. GITHUB DELIVERY
>
> Create a dedicated Day 18 implementation folder following the existing repository conventions.
>
> Keep the structure clean and understandable.
>
> Suggested structure (adapt after inspecting the actual workspace):
>
> ```text
> Day-18/
> ├── 01-Code/
> │   └── production-ready-ai-service/
> │       ├── app/
> │       ├── tests/
> │       ├── evals/
> │       ├── Dockerfile
> │       ├── compose.yaml
> │       ├── pyproject.toml
> │       ├── uv.lock
> │       ├── .dockerignore
> │       ├── .env.example
> │       ├── README.md
> │       └── RUNBOOK.md
> ├── 02-Learning-Activities/
> ├── 03-Evidence/
> ├── 04-Reports/
> └── README.md
> ```
>
> Adapt the layout to the existing repository structure.
>
> ### Git requirements
>
> - Inspect Git status before changes.
> - Do not commit secrets.
> - Do not rewrite previous commit history.
> - Use meaningful commit messages.
> - Commit Day 18 work separately.
> - Push to the existing private repository.
> - Verify the pushed commit.
> - Verify GitHub Actions status.
> - Verify links before including them in documentation.
>
> Do not claim that a push or CI run succeeded until confirmed.
>
> ---
>
> # 12. FINAL GOOGLE DOC – MANDATORY
>
> Create a **native Google Doc directly in my Google Drive**.
>
> Follow the professional formatting and evidence standards established in Day 12–17 documentation.
>
> Do not create a local Word document as the final deliverable.
>
> The Google Doc should contain:
>
> 1. Professional title page.
> 2. Day 18 overview.
> 3. Learning objectives.
> 4. Technical architecture.
> 5. Project requirements and implementation.
> 6. FastAPI implementation.
> 7. Authentication and security.
> 8. Reliability engineering.
> 9. Retry and fallback strategy.
> 10. Circuit breaker and rate limiting.
> 11. Docker deployment.
> 12. CI/CD implementation.
> 13. Evaluation results.
> 14. Observability.
> 15. Runbook.
> 16. LLMOps lifecycle mapping.
> 17. Learning activity outputs.
> 18. Testing and validation results.
> 19. Evidence-mapping table.
> 20. GitHub repository and commit links.
> 21. Limitations and unresolved issues.
> 22. Final rubric self-assessment.
> 23. Conclusion.
>
> ### Documentation requirements
>
> - Numbered headings and subheadings.
> - Professional typography and spacing.
> - Tables where useful.
> - Genuine screenshots embedded near the relevant explanations.
> - Figure numbers and descriptive captions.
> - Clear explanations of implementation decisions.
> - Actual test outputs and measured results.
> - Direct, verified GitHub links.
> - No fabricated claims.
> - Include a table mapping every official requirement to implementation, evidence, and status.
>
> The document should be detailed enough for an instructor to review without needing me to explain the implementation verbally.
>
> After creating the document:
>
> - Verify that it exists in Google Drive.
> - Open it and inspect the contents.
> - Verify embedded screenshots.
> - Verify headings and tables.
> - Verify GitHub links.
> - Verify that the document is accessible through its intended sharing settings.
>
> If direct Google Drive document creation is unavailable, do not silently replace it with a local DOCX. Explain the blocker and provide the best supported alternative.
>
> ---
>
> # 13. RUBRIC SELF-ASSESSMENT
>
> The official Day 18 practical lab rubric uses a 1–5 scale.
>
> Evaluate honestly:
>
> | Criterion | Target |
> |---|---|
> | Deployment reproducibility | >= 3/5 |
> | Reliability controls | >= 3/5 |
> | CI gates including evaluations | >= 3/5 |
> | Runbook | >= 3/5 |
> | Security | >= 3/5 |
>
> Calculate the actual average.
>
> Passing requires:
>
> - Average >= 3.5/5.
> - No individual criterion below 3/5.
>
> Do not award scores based on implementation claims alone. Use the available evidence.
>
> If the score does not pass, identify the missing work and attempt to fix it.
>
> ---
>
> # 14. EXECUTION ORDER
>
> Follow this sequence:
>
> **Phase 1 – Inspection**
> - Read instructions and previous work.
> - Inspect the workspace and repository.
> - Establish Day 18 architecture.
>
> **Phase 2 – Implementation**
> - FastAPI.
> - Pydantic.
> - Authentication.
> - Rate limiting.
> - Timeouts.
> - Retries and jitter.
> - Fallback.
> - Circuit breaker.
> - Graceful degradation.
> - Streaming.
>
> **Phase 3 – Deployment**
> - Dockerfile.
> - Compose.
> - Environment configuration.
> - Health checks.
> - Clean-clone verification.
>
> **Phase 4 – Testing and evaluation**
> - Unit and integration tests.
> - Reliability and chaos tests.
> - Security tests.
> - Evaluation suite.
> - CI pipeline.
>
> **Phase 5 – Observability and runbook**
> - Instrumentation.
> - Structured logging.
> - Metrics.
> - Tracing.
> - Alerts.
> - Incident and rollback procedures.
>
> **Phase 6 – Learning activities**
> - Prepare practical outputs and notes for all four activities.
> - Clearly distinguish implementation completion from video viewing completion.
>
> **Phase 7 – Evidence**
> - Capture genuine screenshots.
> - Organize evidence.
> - Map evidence to requirements.
>
> **Phase 8 – GitHub**
> - Commit.
> - Push.
> - Verify remote files and CI.
>
> **Phase 9 – Google Doc**
> - Create native Google Doc.
> - Embed screenshots.
> - Add evidence mapping.
> - Verify the finished document.
>
> **Phase 10 – Final audit**
> - Review every requirement.
> - Calculate rubric scores.
> - List completed and pending items.
> - Update the training progress records if appropriate.
>
> Do not skip phases simply because the implementation appears to work.
>
> ---
>
> # 15. IMPORTANT EXECUTION RULES
>
> 1. Work independently and make reasonable engineering decisions.
> 2. Do not ask me to approve every small implementation decision.
> 3. Ask only when a genuinely necessary credential, permission, or external decision is missing.
> 4. Never ask me to paste API keys into chat.
> 5. If a credential is required, instruct me to enter it securely into the local terminal or `.env` file.
> 6. Never print or commit secrets.
> 7. Preserve all earlier training deliverables.
> 8. Prefer real tests over simulated claims.
> 9. Use mocks only when appropriate for deterministic CI testing.
> 10. Keep the implementation understandable and explainable for an engineering review.
> 11. Do not prematurely stop after writing files; run the application and verify it.
> 12. Do not create fake deployment URLs or fake GitHub Actions results.
> 13. If cloud deployment is not available, complete and verify local Docker deployment and state that clearly.
> 14. Keep the README, runbook, Google Doc, and actual implementation consistent.
> 15. Continue until all feasible tasks are completed.
>
> # 16. FINAL RESPONSE FORMAT
>
> When everything is finished, give me a concise but complete completion report containing:
>
> 1. Overall Day 18 status.
> 2. Implemented features.
> 3. FastAPI endpoints.
> 4. Reliability controls.
> 5. Docker deployment status.
> 6. CI/CD status and GitHub Actions result.
> 7. Test and evaluation results.
> 8. Observability status.
> 9. Runbook status.
> 10. Learning activity completion status, including videos still awaiting my viewing.
> 11. GitHub repository URL and final commit hash.
> 12. Google Doc URL.
> 13. Evidence folder location.
> 14. Rubric scores and average.
> 15. Any remaining manual actions for me.
>
> Use accurate statuses:
>
> - Completed and verified.
> - Completed but not independently verified.
> - Pending my action.
> - Blocked.
>

## 6. Deliverable links
Google Doc: https://docs.google.com/document/d/15PfATln9oGggM40NijJ_loeWblp9nu-dpUDEvQc3Qns/edit
