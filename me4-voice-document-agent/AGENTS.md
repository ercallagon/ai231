# Swift ME4 engineering guidance

Read [STATUS.md](docs/STATUS.md) and [DECISIONS.md](docs/DECISIONS.md) before starting. Keep current decisions and verified progress in those files. Keep local experiments and the architecture review under ignored `scratch/`.

- Prefer simple, reliable, fast solutions and mature components with straightforward integration. Reuse ME3 components when evidence supports them. Replace them when a focused comparison shows a better overall option.
- Define observable acceptance criteria. Screen credible candidates, run the smallest representative tests, eliminate weak options, and compare the finalists on the same workload. Look for another challenger only when a finalist misses a requirement or a credible simpler option remains untested. Stop when a candidate passes and additional investigation is unlikely to change the choice.
- Validate each real service independently before integration. Establish a small working vertical slice through the qualified components early, then extend it incrementally.
- Give each agent run one primary objective and clear pass or fail criteria. Avoid large batches of unverified changes.
- Start with focused tests and real smoke checks. Run broad regression suites at meaningful milestones. Prefer a demonstrable user-facing result over extensive mocks. Label mock evidence separately from live, hardware, or end-to-end results.
- Fail fast on provider, authentication, quota, or architecture blockers. Record the observed failure, stop speculative retries, and resolve the blocker or switch to a qualified alternative before building around it.
- Use authorized provider credits, respect actual limits, log usage and spending, and bound retries and runtime to prevent runaway usage. Avoid arbitrary call caps and per-test approvals within existing authorization. Get permission before sending confidential documents to a provider.
