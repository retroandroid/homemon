# Contributing to HomeMon

Fork the repository, create a branch in your fork, and open a pull request
against `main`. Describe the problem, what changed, and how you tested it.
For desktop, networking, or sensor changes, include the OS and relevant hardware.

## Run the checks

Install Python 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/).
From the checkout, run:

```sh
uv sync --locked
make lint typecheck test
```

The GitHub workflow also tests PostgreSQL, Docker, and the Windows and Linux
desktop builds. Follow [the deployment guide](docs/deployment.md) if you need
a local Docker stack for your change.

Please use synthetic device names and remove tokens, setup links, and private
network details from logs or screenshots. See [Security](SECURITY.md) for
reporting a vulnerability privately.

Contributions are licensed under the [MIT License](LICENSE).
