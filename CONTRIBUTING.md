# Contributing to HonTex

HonTex is an open-source project maintained by **Ivan Cuyler**. Anyone is welcome to fork the repository, experiment, file bug reports, or open a Pull Request for review!

## How Open-Source Contributions Work Here
- Direct pushes to `main` are restricted to the repository maintainer.
- To contribute code:
  1. **Fork** the repository on GitHub.
  2. Create a feature or fix branch (`git checkout -b fix/my-improvement`).
  3. Keep the core backend **zero external runtime dependencies** (Python 3.7+ stdlib only) and the frontend vanilla HTML/CSS/JS.
  4. Verify syntax & tests locally:
     ```bash
     python3 -m py_compile app/server.py app/version.py app/install_tinytex.py app/hontex/*.py
     for f in app/web/js/*.js; do node --input-type=module --check < "$f"; done
     python3 -m unittest discover -s tests -v
     ```
  5. Open a **Pull Request** describing your change clearly.

## Reporting Crashes or Install Failures
HonTex includes built-in sanitized crash and install-failure reporting (**Settings → Crash & Bug Reports → Send Bug Report to GitHub**). You can also open an Issue directly using our issue templates.
