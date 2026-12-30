# Contributing

## Setup

```sh
pip install .
```

## Tests

```sh
python -m unittest discover -s tests
```

Tests run against a fake transport and need no Deskline account and
no QuickBooks company file.

## Generated code

The typed per-type wrapper methods in
`src/deskline_quickbooks/client.py` and the bundled `openapi.json`
come from the Deskline OpenAPI document. When the API changes,
regenerate from the new document instead of editing generated
methods by hand.

## Releases

Releases are cut by release-please from conventional commits on
`main`. Do not bump versions by hand.
