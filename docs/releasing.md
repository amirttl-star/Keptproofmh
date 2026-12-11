# Releasing

keptproof is published on PyPI as **`keptproofmh`**. The import package and the command stay
`keptproof`:

```bash
pip install keptproofmh
keptproof --version
```

Publishing uses PyPI Trusted Publishing from GitHub Actions, so no PyPI password or token is stored
in the repository, in GitHub secrets or anywhere else.

## One-time setup

1. Create a PyPI account at https://pypi.org/account/register and turn on two-factor authentication.
2. Open https://pypi.org/manage/account/publishing/ and add a **pending publisher** (GitHub):

   | Field | Value |
   |---|---|
   | PyPI Project Name | `keptproofmh` |
   | Owner | `amirttl-star` |
   | Repository name | `Keptproofmh` |
   | Workflow name | `publish.yml` |
   | Environment name | `pypi` |

A pending publisher does not reserve the name; the first successful publish does. A publisher added
earlier with the environment left empty still works, but naming `pypi` lets only that environment
publish.

3. In GitHub, open **Settings → Environments → New environment**, name it `pypi`, turn on
   **Required reviewers** and add yourself, and under **Deployment branches and tags** allow only
   `main`. The publish job waits in this environment until a reviewer approves it, so the upload to
   PyPI always needs a person's click, even if the workflow is started by mistake.

## Each release

1. Make sure `main` is green and `CHANGELOG.md` describes the release.
2. Set the version in `src/keptproof/__init__.py` (and `CITATION.cff`), merge to `main`.
3. In GitHub: **Actions → publish → Run workflow**, branch `main`, and type the version exactly as in
   the code. The workflow builds the package, checks its PyPI description, installs the wheel, runs
   the tests against it, refuses to continue if the version does not match, and then waits for your
   approval in the `pypi` environment before it publishes.
4. Create the GitHub release: **Releases → Draft a new release**, tag `v<version>` on `main`, mark
   alpha and beta versions as pre-releases, and attach the demo reports from
   `keptproof run --out runs/release`.
5. Check https://pypi.org/project/keptproofmh/ and run `pip install keptproofmh==<version>` in a
   fresh environment.

A version number can be published only once. If a release is wrong, yank it on PyPI and publish the
next version; do not try to reuse the number.

Before the first public release, also confirm: the repository is public (the PyPI page links to it,
and the README image is served from it), the scenarios have had the review the README promises, and
the limits section still describes the release.
