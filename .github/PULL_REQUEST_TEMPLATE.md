## Summary
- What changed and why.

## Verification
- [ ] `ruff check .` and `mypy app core infra` pass
- [ ] `pytest` passes locally
- [ ] `scripts/install_smoke.py` passes (base install without optional extras)
- [ ] If touching ranking, impact, or test selection: walk-forward / RTS evidence attached per `ADR-003`
- [ ] No hardcoded local paths or credentials introduced
