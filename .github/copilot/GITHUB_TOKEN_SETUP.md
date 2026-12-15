# GitHub Token Setup

## Token location

The GitHub personal access token for the `gh` CLI and API calls is stored in:

```
~/.github-token
```

Check this file before asking for a token. Never commit it and never print it.

## Releases

Do not publish releases with the token. A release without the zip that
`release.yml` builds leaves an immutable tag that HACS cannot install. The
procedure is in [docs/RELEASE_OPERATIONS.md](../../docs/RELEASE_OPERATIONS.md).

## Permissions

The token needs the `repo` scope. It is used for pull requests, review replies
and repository settings, not for creating releases.

## Renewing the token

Create a new token at
`https://github.com/settings/tokens/new?scopes=repo&description=CLI`, then store
it with restrictive permissions:

```bash
echo "<token>" > ~/.github-token
chmod 600 ~/.github-token
```
