"""Fail when a private key can reach an image built from a given Containerfile.

Stdlib only. Models what Docker/Podman do with a build context:

1. the context is every file under ``--context`` minus the ``.dockerignore`` effect
   (``<Containerfile>.dockerignore`` when it exists, else ``<context>/.dockerignore``);
2. the image receives what the ``COPY``/``ADD`` instructions name (``--from`` copies
   excluded) out of that filtered context.

A finding is (a) any surviving file whose NAME says it is key material (``*.key``,
``*.pem``, ``*.p12``, ``*.pfx``, ``id_rsa*``, ``id_ed25519*``) anywhere in the filtered
context, or (b) any surviving file under a COPY source whose CONTENT carries a PEM
``PRIVATE KEY`` armour line. Certificates (``*.crt``) are public and allowed.

Usage:  python check_context_keys.py --containerfile F --context DIR   (exit 1 on a finding)
"""

from __future__ import annotations

import argparse
import re
import shlex
import sys
from fnmatch import fnmatch
from pathlib import Path

KEY_NAME_PATTERNS = ("*.key", "*.pem", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*")
_ARMOUR = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_MAX_SCAN_BYTES = 2_000_000


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Docker ``.dockerignore`` glob -> regex over a '/'-separated relative path."""
    parts = pattern.strip("/").split("/")
    out: list[str] = []
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        if part == "**":
            out.append(".*" if last else "(?:[^/]+/)*")
            continue
        piece = ""
        i = 0
        while i < len(part):
            ch = part[i]
            if ch == "*":
                piece += "[^/]*"
            elif ch == "?":
                piece += "[^/]"
            elif ch == "[":
                j = part.find("]", i + 1)
                if j == -1:
                    piece += re.escape(ch)
                else:
                    body = part[i + 1 : j]
                    if body.startswith("!"):
                        body = "^" + body[1:]
                    piece += "[" + body + "]"
                    i = j
            else:
                piece += re.escape(ch)
            i += 1
        out.append(piece if last else piece + "/")
    return re.compile("^" + "".join(out) + "$")


def load_ignore(path: Path | None) -> list[tuple[bool, re.Pattern[str]]]:
    """Return ``[(negated, regex)]`` in file order; a missing file ignores nothing."""
    rules: list[tuple[bool, re.Pattern[str]]] = []
    if path is None or not path.is_file():
        return rules
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        rules.append((negated, _glob_to_regex(line[1:] if negated else line)))
    return rules


def is_ignored(rel: str, rules: list[tuple[bool, re.Pattern[str]]]) -> bool:
    """Last matching rule wins; a rule that matches a parent directory covers its children."""
    ignored = False
    segments = rel.split("/")
    prefixes = ["/".join(segments[: n + 1]) for n in range(len(segments))]
    for negated, regex in rules:
        if any(regex.match(prefix) for prefix in prefixes):
            ignored = not negated
    return ignored


def ignore_file_for(containerfile: Path, context: Path) -> Path | None:
    specific = containerfile.with_name(containerfile.name + ".dockerignore")
    if specific.is_file():
        return specific
    root = context / ".dockerignore"
    return root if root.is_file() else None


def copy_sources(containerfile: Path) -> list[str]:
    """Sources of COPY/ADD instructions that read the build context (not ``--from``)."""
    text = containerfile.read_text(encoding="utf-8")
    text = re.sub(r"\\\s*\n", " ", text)
    sources: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not re.match(r"(?i)^(COPY|ADD)\s", stripped):
            continue
        tokens = shlex.split(stripped, posix=True)[1:]
        flags = [t for t in tokens if t.startswith("--")]
        if any(f.startswith("--from") for f in flags):
            continue
        args = [t for t in tokens if not t.startswith("--")]
        sources.extend(args[:-1])
    return sources


def _is_key_name(name: str) -> bool:
    return any(fnmatch(name, pat) for pat in KEY_NAME_PATTERNS)


def _walk(context: Path, rules: list[tuple[bool, re.Pattern[str]]]) -> list[str]:
    """Relative paths of every file that survives the ignore file (pruning ignored dirs)."""
    has_negation = any(neg for neg, _ in rules)
    kept: list[str] = []
    stack = [context]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            rel = entry.relative_to(context).as_posix()
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if not has_negation and is_ignored(rel, rules):
                    continue
                stack.append(entry)
            elif not is_ignored(rel, rules):
                kept.append(rel)
    return kept


def find_private_keys(containerfile: Path, context: Path) -> list[str]:
    """Human readable findings; empty means the image cannot carry a private key."""
    rules = load_ignore(ignore_file_for(containerfile, context))
    survivors = _walk(context, rules)
    findings = [f"key-like file name in context: {rel}" for rel in survivors if _is_key_name(Path(rel).name)]
    sources = [s.strip("/").removeprefix("./") for s in copy_sources(containerfile)]
    for rel in survivors:
        if not any(src in ("", ".") or rel == src or rel.startswith(src + "/") for src in sources):
            continue
        path = context / rel
        try:
            if path.stat().st_size > _MAX_SCAN_BYTES:
                continue
            if _ARMOUR.search(path.read_bytes()):
                findings.append(f"PEM private key content in COPY'd file: {rel}")
        except OSError:
            continue
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--containerfile", required=True, type=Path)
    parser.add_argument("--context", required=True, type=Path)
    args = parser.parse_args(argv)
    findings = find_private_keys(args.containerfile.resolve(), args.context.resolve())
    for finding in findings:
        print(f"FAIL {args.containerfile}: {finding}", file=sys.stderr)
    if not findings:
        print(f"OK {args.containerfile}: no private key can reach the image")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
