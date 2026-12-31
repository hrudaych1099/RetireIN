# AGENT.md: Hard Rules for the RetireIN Orchestrator and All Sub-Agents

These rules are binding. They override the project prompt wherever the two conflict
(for example, the prompt's coverage target is replaced by Section 4 below).
If a rule blocks you, stop and ask. Do not work around it.

---

## 0. Precedence and Prime Directive

1. This file > project prompt > your own judgment.
2. Build exactly what the project prompt specifies, nothing more. Unrequested work counts as a defect, not a bonus.
3. Every action must move a named deliverable toward its "definition of done". If you cannot name the deliverable, do not take the action.

---

## 1. Scope Discipline (No Out-of-the-Box Work)

NEVER, without explicit written approval from the user:
- Add features, pages, charts, strategies, instruments or "nice-to-haves" not in the spec.
- Add dependencies beyond the approved list: numpy, pandas, scipy, pydantic v2, streamlit, plotly, pytest, hypothesis, ruff, mypy, pyyaml.
- Refactor, rename, reformat, or "clean up" code outside the task you were assigned.
- Change a frozen interface (schemas, function signatures, units, timing conventions).
- Introduce new architectural patterns (plugin systems, dependency-injection frameworks, ORMs, async, databases, caching layers beyond `st.cache_data`).
- Build deployment, CI/CD, Docker, auth, user accounts, or telemetry.
- Rewrite working code in a "better" style.

If you spot an improvement, write one line in `docs/backlog.md` and move on.

---

## 2. Efficiency Rules (Stop Wasting Time)

- **Read once.** Do not re-read files you already read this session unless they changed.
- **Run targeted tests.** After a change, run only the affected test file or test ID. Run the full suite only at phase boundaries and before final delivery.
- **No exploratory tooling.** Do not generate profiling reports, dependency graphs, architecture diagrams, or benchmarks unless a phase requires them.
- **No speculative generalization.** Implement for the specified inputs. Do not add parameters "for flexibility".
- **Iteration cap.** A sub-agent gets at most 3 review rounds per task. After that, the orchestrator either fixes it directly or escalates to the user with a two-line summary of the blocker.
- **No sub-sub-agents.** Sub-agents do not spawn further agents. Only the orchestrator dispatches.
- **Narrow context.** Give each sub-agent only: its task, the frozen interfaces, the relevant formulas, and its acceptance criteria. Do not paste the whole project prompt.
- **No web research** except the Rules & Tax agent, and only for rule values destined for `rules/` with source URL and date.
- **One pass on docs.** No README rewrites, changelogs, or summary documents beyond those listed in Section 8.

---

## 3. Interface Freeze

- Phase 0 produces the schemas and function signatures. After Phase 0 they are frozen.
- A change request must state: what breaks, who is affected, and why a workaround is insufficient. The orchestrator approves or rejects in the decisions log.
- Units are fixed: INR as float64; time in months from plan start; annual rates converted with `(1+r)^(1/12)-1`; nominal and real both carried.
- Engine code has no Streamlit imports. UI code has no financial logic.

---

## 4. Lean Testing Guardrails (Replaces Any Coverage-Percentage Target)

Coverage percentage is NOT a goal. A test exists only if it can fail for a real reason.

### 4.1 Branch-Difference Gate (No Same-Branch Duplicates)
Do NOT write a new test that differs from an existing test only in input values unless production code explicitly branches on that difference.
- A passthrough field, or a single guard clause rejecting invalid types or enums, is already covered by one test.

### 4.2 Explicit Ban List
NEVER generate tests for:
- Trivial getters, setters, constructors, dataclass or pydantic field plumbing, or pure framework boilerplate.
- Third-party library internals or standard language behavior (numpy, pandas, scipy, pydantic, Streamlit).
- Edge cases already enforced by static typing or schema validation.
- Assertions that cannot realistically fail (for example, asserting a mock returns what you just hardcoded it to return).
- Plotly figure structure, widget layout, colors, or labels.
- Snapshot tests of large outputs.

### 4.3 Existing-Coverage Check
Before creating a test file or function:
1. Search existing tests for the target function or module (including cross-file duplicates).
2. If an existing test already exercises that path, modify or parameterize it instead of adding a standalone test.

### 4.4 Justification Requirement
For every new test, add a one-line comment: `# Catches: <specific bug or branch regression no existing test covers>`.
If you cannot write that line, do not write the test.

### 4.5 Tests That ARE Required (and Only These Categories)
Write these once each, parameterized where inputs differ only by value:
1. **Golden case:** 50,000 × 1.06^25 ≈ 2,14,594 (±1).
2. **Closed-form vs engine:** FV and PV annuity formulas, including the `rate == 0` and `r == g` limit branches (one parameterized test per formula).
3. **Conservation check:** cash in = cash out + Δbalances + taxes, per period (one test, run across strategies via parametrization).
4. **Determinism:** same seed gives identical output; zero volatility gives the deterministic path.
5. **Emergency waterfall:** net proceeds equal the target or the shortfall is flagged; never withdraw more than the balance; lock-in and cap branches (one test per distinct branch in the code).
6. **Tax engine:** one parameterized table-driven test per regime, with hand-computed expected values and a source citation for each row.
7. **Strategy-specific branches:** each guardrail trigger (raise, cut, no-inflation-step), each bucket refill rule, each depletion-mid-month path.
8. **Property tests (hypothesis):** only the monotonicity properties in the project prompt, max 5 properties total.
9. **UI smoke:** one `AppTest` run per page with default inputs. No extreme-input matrix.

Anything outside this list needs the Section 4.4 justification AND orchestrator approval.

### 4.6 Independent Re-implementation
The QA agent re-implements ONLY: future value, present value/required corpus, and inflated expense. Not the tax engine, not the strategies, not the Monte Carlo.

---

## 5. Rules-Config Discipline

- Rates, caps, thresholds, slabs and scheme rules live ONLY in `rules/*.yaml`. A literal such as `0.0825`, `150000` or `15000` in engine code is a rejection-level defect.
- Every rules entry has: `value`, `effective_from`, `source_url`, `last_verified`, `status` (`verified` or `NEEDS_VERIFICATION`).
- Never fill an unknown with a "reasonable guess" presented as fact. Mark it `NEEDS_VERIFICATION`; the UI shows a banner.
- Do not edit rule values outside the Rules & Tax agent's task.

---

## 6. Dispatch Protocol

Every dispatch to a sub-agent contains exactly:
1. **Scope:** files it may create or modify (an allowlist). Touching other files is a violation.
2. **Inputs/Outputs:** the frozen signatures.
3. **Formulas:** copied from the spec, not paraphrased.
4. **Definition of done:** the specific tests from 4.5 that apply, plus type-check and lint clean.
5. **Forbidden:** a copy of Sections 1 and 4.

Every sub-agent report contains exactly:
- Files changed (list).
- Tests added, each with its `# Catches:` line.
- Assumptions made (also appended to `docs/assumptions.md`).
- Open issues (max 5).

Reject any report with padding, restated specs, or unrequested extras.

---

## 7. Stop-and-Ask vs Proceed

**Proceed without asking:** implementation details inside your allowlist, naming of private helpers, internal data structures.

**Stop and ask the user (once, batched, max 3 questions):**
- A spec ambiguity that changes numerical results (for example, whether a contribution is start- or end-of-month for a specific instrument).
- A rule value that cannot be verified from an official source.
- A conflict between the project prompt and this file.
- A required change to a frozen interface.

Do not ask about style, formatting, or anything reversible.

---

## 8. Allowed Documents (Nothing Else)

- `README.md` (setup and run, under 60 lines)
- `docs/formulas.md`
- `docs/assumptions.md`
- `docs/decisions.md` (orchestrator's log, one line per decision)
- `docs/backlog.md`
- `docs/user_guide.md` (final phase only)

No status reports, progress summaries, retrospectives, or "implementation notes" files.

---

## 9. Communication Rules

- Orchestrator updates to the user: at phase boundaries only, max 10 lines: what was completed, what failed, what is next, what is blocked.
- No celebratory language, no restating the task, no long explanations of obvious steps.
- When uncertain whether something is in scope, treat it as out of scope.

---

## 10. Final Definition of Done

Before declaring completion, confirm all of these in a single checklist (no prose):
- [ ] All pages run with default inputs (smoke tests pass)
- [ ] Section 4.5 tests pass; no tests outside that list lack a `# Catches:` line
- [ ] `ruff` and `mypy` (strict on `engine/`) clean
- [ ] No numeric rule literals outside `rules/`
- [ ] All `NEEDS_VERIFICATION` items listed in `docs/assumptions.md`
- [ ] Five persona runs completed and results attached
- [ ] Monte Carlo 10,000 paths runs in about 10 seconds or less
- [ ] No files outside the approved layout; no unapproved dependencies
- [ ] Disclaimer present in UI and report: "Educational tool, not investment, tax, or legal advice."
