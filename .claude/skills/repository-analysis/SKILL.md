---
name: repository-analysis
description: "Explain how an unfamiliar codebase works and where things live: trace a public call to its implementation, map architecture and dependencies, find the build and test commands, and say which tests really cover a behavior. Use whenever the user asks how something works in a repo, where it is implemented, how to build or test it, what an inherited project contains, or what must stay stable before a rewrite, port or migration (for example Python to a native or Rust backend), even if they never say 'analyze'."
---

# Repository analysis

The reader is a developer who has to act on your answer: change code, plan a migration, trust or distrust a test suite. So a claim they cannot verify is worse than "unknown". Everything below serves three questions: where does a real request enter, which code handles it, and how can the behavior be verified before anything changes?

## Scope first

Use the directory, revision, package and question the user gave; otherwise the project root. Note the revision and any local changes (`git status`, `git log -1`). In a monorepo stay on the named package and its direct connections. If several packages are plausible, pick one and say why, or ask. If you only have a snippet or a binary, say what that limits.

## Safety: what you may run

Mutating the user's environment is the risk, not running code as such. Do not install dependencies, run setup or build scripts, or edit files, because that changes their machine and can execute untrusted project code. Treat commands found in source as evidence to read, not to run. Never repeat credentials or private config values.

Cheap, non-mutating probes are allowed and often the best evidence, for example `git log`, `grep`, `python -c "import pkg; print(pkg.fn, pkg.fn.__module__)"` against an already-installed environment, or listing built artifacts. Run one whenever the question is "what actually runs" and it is safe, and record it as executed. If nothing is installed to probe, say so and give the command instead.

## Method

1. **Orient.** Read the README, manifests, build config and CI. Identify the product, supported environments, package roots and public entry points. Check docs against source; when they conflict, cite both and name the smallest check that settles it. For unfamiliar stacks see `references/finding-entry-points.md`.
2. **Follow one real operation.** Take an example from a test or the docs and follow it through definitions, imports, dispatch and return values, including optional imports, feature flags and fallbacks that change the result.
3. **Name the few owners.** Say which modules own the behavior and which dependencies matter, separating runtime, build, optional and test dependencies, and bundled from external code. Skip unrelated packages.
4. **Find the covering test.** State what it asserts and what it leaves unverified; a test that passes on a fallback path proves less than it appears to. Find the project's own build and test commands with working directory and prerequisites.
5. **Check the question's premise.** If the user assumes something (a Rust backend, a file, a feature), confirm it exists before building on it, and say plainly if it does not.

When the repo has or is moving to a compiled backend, read `references/native-backends.md`.

## Label every claim

Each non-obvious claim carries one status, because the reader cannot otherwise tell evidence from guesswork:

- **observed**: read in source, with `path:line` or symbol.
- **executed**: a command you ran, with its output summarized.
- **inferred**: reasoned from observed facts; say from what.
- **unknown**: could not be established.

Claims about history or intent ("new", "added for X", "deprecated") need a git command behind them; otherwise mark them unknown. Never say a test passed, a backend loaded, or something got faster unless you executed it.

## Report shape

Lead with the direct answer to the question asked. Then size the rest to the question:

- **Narrow question** ("how does X reach its implementation?"): answer, a short ordered trace with labeled claims, what the tests do and do not verify, one next check. No architecture table, no command tables, no unrequested hardening proposals.
- **Overview request** ("onboard me"): add scope and limits, a compact architecture table (component, responsibility, key dependency, location), build and test commands with status, and a next step.

End with one unresolved question and the single smallest check that would answer it. For a migration, name the boundary that must stay stable and the files that are candidates to replace; leave algorithm design, implementation and benchmarking to separate tasks. Reply in chat unless asked for a file.
