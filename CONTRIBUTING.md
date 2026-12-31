# Contributing

Thanks for helping with `repoloop`.

## Setup

```bash
git clone https://github.com/merto20/repoloop.git
cd repoloop
uv sync --all-packages --all-extras
```

## Checks

```bash
uv run ruff format packages tests
uv run ruff check packages tests
uv run pyright packages tests
uv run pytest -v
```

## Languages and adapters

See [docs/contributing-and-languages.md](./docs/contributing-and-languages.md) for Tree-sitter grammars, `.scm` queries, golden fixtures, and storage adapters.

## Pull requests

- Keep companion CLI names (`docindex`, `repomem`, `shellslim`) unless the change is an intentional rename.
- Do not commit secrets, `.env` files, or local index directories.
- Leave `.repomem/events.jsonl` free of credentials and tokens.
