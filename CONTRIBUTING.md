# Contributing

Bug reports and pull requests are welcome.

## Development workflow

1. Fork the repository and create a branch for your change.
2. Keep the backend restricted to the Python 3.8+ standard library and the frontend to vanilla HTML/CSS/JS.
3. Run the checks locally before opening a PR:
   ```bash
   python3 -m compileall -q app build tests
   for f in app/web/js/*.js; do node --input-type=module --check < "$f"; done
   python3 -m unittest discover -s tests -v
   ```
4. Open a pull request against `main` with a brief summary of the change.

## Reporting issues

Use the issue templates or **Settings -> Diagnostics -> Send Bug Report to GitHub** inside the app (which strips tokens and local paths automatically).
