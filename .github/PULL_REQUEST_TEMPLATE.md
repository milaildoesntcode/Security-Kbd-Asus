## Summary

Describe the change and why it is needed.

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Documentation
- [ ] Refactor / maintenance

## Testing

Describe how you tested the change.

- [ ] `python3 -m py_compile daemons/security-kbd-asus.py gui/security-kbd-asus-gui.py`
- [ ] `for f in scripts/*.sh; do bash -n "$f"; done` (`bash -n scripts/*.sh` would only check the first file)
- [ ] Manual service/GUI test on ASUS hardware (if applicable)

## Checklist

- [ ] Updated README/docs if behavior or options changed
- [ ] Updated CHANGELOG if user-visible
- [ ] Kept v1 Linux scope unchanged (portable work belongs in a v2 branch)
