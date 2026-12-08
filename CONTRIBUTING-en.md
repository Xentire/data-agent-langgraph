[中文](./CONTRIBUTING-zh.md) | English

# Contributing

This repository is a derivative work of
[spring-ai-alibaba/DataAgent](https://github.com/spring-ai-alibaba/DataAgent),
licensed under the Apache License 2.0 (see [`NOTICE`](./NOTICE) and
[`docs/ATTRIBUTION.md`](./docs/ATTRIBUTION.md)). Please read the three rules below
before opening a pull request.

## 1. Run these before committing

```bash
# Decision layer (Python)
cd agent-service
pytest -q                         # current baseline: 58 passed
ruff check app tests
python scripts/check_boundary.py  # layering guard: api -> service -> repository -> domain

# Gateway (Java), when Java code changed
./mvnw -pl data-agent-management test

# Pre-publish check: license files, plaintext secrets, absolute local paths
python scripts/prepub_check.py
```

## 2. Copyright and attribution (Apache 2.0, Section 4(b))

The upstream header `Copyright 2024-2026 the original author or authors.` must not be
modified in any way — do not delete it, do not rewrite the year, do not replace it
with your own name.

- **Modifying an upstream file**: add one line after `package` (Java) or after the
  imports (Python):
  ```java
  // Modified by <name>, <yyyy-MM>: <one line describing the change>
  ```
- **Adding a new file**: use your own copyright header.
  - Python: `# Copyright <year> <name>` + `# SPDX-License-Identifier: Apache-2.0`
  - Java: keep the repository-wide Apache header (checkstyle validates it line by line),
    then add `// New file in the DataAgent derivative ...` after `package`.
- **Deleting an upstream file**: state which file and why in the commit message.
- `.env`, `scripts/dev/local.env` and `.run/` are gitignored — never use `git add -f`.

## 3. Code style

- Java: formatted by `mvn spotless:apply`, validated by `mvn checkstyle:check`.
  Commit format: `type(module): message`, e.g. `feat(agent): retry Python execution node`.
- Python: `ruff` configuration lives in `agent-service/pyproject.toml`
  (`E/F/I/UP/B/ASYNC`, line length 120). One node per file, and nodes may only reach
  the outside world through `GraphDeps` — `check_boundary.py` rejects imports that
  bypass the layering.
- Any change to the wire frame format must be mirrored in the Java
  `SseProtocolAdapter` and in `test_wire_contract.py`.

## 4. Issues and pull requests

- Bugs and feature requests: open an issue in this repository with reproduction steps
  and relevant logs.
- Security issues: follow [`SECURITY.md`](./SECURITY.md) and report privately.
- Problems in **upstream** implementation (vector store connectors, dependency
  conflicts, etc.) should also be reported upstream:
  <https://github.com/spring-ai-alibaba/DataAgent/issues>.

The upstream contribution process (CLA, `make` based local CI) does not apply here.
