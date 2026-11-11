# Package Validation

November 10, 2026. All checks used disposable workspaces and made zero model API calls.

| Check | Result |
| --- | --- |
| ZIP extracted outside the originating repository | Standalone source/data/docs available; all local Markdown links resolved |
| Fresh core environment and editable installation | Installed successfully with public Python dependencies; ARE absent |
| Core suite in the fresh environment | 13 tests: 11 passed, 2 optional dependency checks skipped |
| Native τ² environment, with copied immutable source/data verified against all 126 pinned hashes | Preparation succeeded; 13 tests: 12 passed, optional Web check skipped |
| Optional Web/component suite from the extracted package | 46 tests: 45 passed, optional τ² check skipped |
| PM-Bench preparation from the fresh core environment | Succeeded; bundled scenario hash matched the pinned provenance |
| Originating repository regression suite | 429 tests: 428 passed, 1 optional check skipped |

Native τ² and optional Web checks reused installed third-party dependency interpreters; application imports resolved to the extracted package. Core setup used a newly created environment. The dependency cache was placed inside the temporary workspace for sandbox compatibility.

Runtime Python ASTs matched the originating implementation for 36 source files. The inherited developer HTML report received English presentation text. Multilingual runtime/test literals use Unicode escapes with their values preserved. The source manifest records delivered and original hashes and every export transformation. Verify those hashes on receipt before editing.

Package setup is repeatable after a partially completed installation. The exported folder contains no virtual environment, credentials, personal workspace, Git history, or prior experiment trajectories. Existing historical packages remain preserved separately.
