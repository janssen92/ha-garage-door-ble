# Contributing

Thanks for helping! Bug reports, test results with other drives and pull requests are welcome.

## Before you start

- For larger changes, open an issue first so we can agree on the approach.
- Never commit real device data: QR code texts, pairing keys, serial numbers or
  Bluetooth addresses. Tests use made-up values.
- Do not send movement commands to a real door while testing unless you can see it.

## Development

Requires Python ≥ 3.14.2 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

CI runs the same checks plus HACS validation and hassfest. Coverage must stay high;
new code comes with tests.

## Pull requests

- One topic per pull request, with a short description of what and why.
- Keep commits small; English commit messages.
- User-visible text goes into `strings.json` and all files in `translations/`.

By contributing you agree that your contribution is licensed under the MIT license
of this project.
