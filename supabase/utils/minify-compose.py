#!/usr/bin/env python3
"""Shrink a Supabase compose file and check it against Dokploy's deploy size limit.

Dokploy writes the compose file and the env file with one shell command that
carries both as base64. On the server that runs the Dokploy panel itself, that
command is a single process argument, and Linux caps one argument at 131072
bytes. A stack that goes over the cap fails to deploy with `spawn E2BIG` in the
Dokploy logs, before any container is touched.

On a remote server the env file does not count, but Dokploy writes its own copy
of the compose (Traefik labels and a network added to every service, about 7 KB
more for this stack) as base64 inside one shell command of about 10 KB. Past
the same cap the deploy fails with `/bin/bash: Argument list too long`. Keep
the compose under REMOTE_BUDGET bytes for a remote server, and pass --target remote
to check against that budget instead of the panel-server one.

This script removes comment-only lines:
  - YAML comments in the compose file itself
  - inside the embedded configs (YAML block scalars), every line that STARTS like
    a comment: `#` (the `#!` line is kept), `-- ` and `// `
It does not parse the embedded languages, so it also drops a line of a heredoc
or multiline string that only looks like a comment. The report prints how many
embedded lines were dropped; -v lists them, so check them before deploying the
minified file. Outside block scalars any line starting with `#` is taken for a
YAML comment, including a continuation line of a multi-line quoted scalar; those
are counted and listed separately.

Usage:
  minify-compose.py docker-compose.yml                    # report only
  minify-compose.py docker-compose.yml -o small.yml       # write the result
  minify-compose.py docker-compose.yml --env stack.env    # include the env in the size check
  minify-compose.py docker-compose.yml -v                 # list dropped lines
Exit code 1 when compose + env (after minifying) are over the budget.
"""
import argparse
import base64
import re
import sys

LIMIT = 131072          # MAX_ARG_STRLEN on Linux
BUDGET = 118000         # documented budget in README.md and TEMPLATE-NOTES.md
REMOTE_BUDGET = 83000   # compose alone, for a stack deployed to a remote server
BLOCK_SCALAR = re.compile(r"""(:|^\s*-)\s*[|>][-+0-9]*\s*$|^[^'"#]*(:|^\s*-)\s*[|>][-+0-9]*\s+#.*$""")


def minify(text):
    """Return (minified text, lines dropped inside block scalars, lines dropped outside)."""
    out, dropped, top = [], [], []
    in_block, block_indent = False, 0
    for line in text.split('\n'):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if in_block:
            if stripped and indent <= block_indent:
                in_block = False
            else:
                is_comment = (
                    (stripped.startswith('#') and not stripped.startswith('#!'))
                    or stripped.startswith('-- ') or stripped == '--'
                    or stripped.startswith('// ')
                )
                if is_comment:
                    dropped.append(stripped)
                else:
                    out.append(line)
                continue
        if stripped.startswith('#'):
            top.append(stripped)
            continue
        if BLOCK_SCALAR.search(line):
            in_block, block_indent = True, indent
        out.append(line)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(out)), dropped, top


def b64len(text):
    return len(base64.b64encode(text.encode()))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('compose')
    parser.add_argument('-o', '--output', help='write the minified compose here')
    parser.add_argument('--env', help='env file deployed with the compose (counts toward the limit)')
    parser.add_argument('-v', '--verbose', action='store_true', help='list dropped comment lines')
    parser.add_argument('--target', choices=('local', 'remote'), default='local',
                        help='where the stack is deployed: on the panel server (local, the default) or on a remote server')
    args = parser.parse_args()

    with open(args.compose) as handle:
        original = handle.read()
    small, dropped, top = minify(original)
    env = ''
    if args.env:
        with open(args.env) as handle:
            env = handle.read()
    if args.verbose:
        for line in dropped:
            print('  drop:', line[:120])
        for line in top:
            print('  drop yaml:', line[:120])
    if args.output:
        with open(args.output, 'w') as handle:
            handle.write(small)

    before = b64len(original) + b64len(env)
    after = b64len(small) + b64len(env)
    print(f'compose: {len(original.encode())} -> {len(small.encode())} bytes ({len(dropped)} comment lines dropped from embedded configs, {len(top)} YAML comment lines)')
    print(f'base64(compose) + base64(env): {before} as is, {after} minified; limit {LIMIT}, keep under {BUDGET}')
    print(f'compose alone, for a remote server: {len(original.encode())} as is, {len(small.encode())} minified; keep under {REMOTE_BUDGET}')
    if args.target == 'remote':
        size_as_is, size_min, budget = len(original.encode()), len(small.encode()), REMOTE_BUDGET
        too_large = 'Too large for a remote server even when minified: move config out of the compose.'
    else:
        size_as_is, size_min, budget = before, after, BUDGET
        too_large = 'Too large even when minified: shorten the env file comments or move config out of the compose.'
    print(f'checked against the {args.target} budget ({budget})')
    if size_min > budget:
        print(too_large)
        return 1
    if size_as_is > budget:
        print('Over the budget as is: deploy the minified file.' if args.output else 'Over the budget as is: rerun with -o to write the minified file.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
