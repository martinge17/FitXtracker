## Summary

<!-- What does this change and why? -->

## Checklist

- [ ] `uv run ruff check .` passes
- [ ] `uv run python -m unittest discover -s tests -v` passes
- [ ] Bruno collection updated if API endpoints changed
- [ ] `uv.lock` regenerated with `uv lock` if dependencies changed (Renovate PRs do this automatically)
- [ ] No credentials, session cookies, or HAR captures committed
