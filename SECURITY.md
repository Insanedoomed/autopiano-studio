# Security policy

## Supported versions

Only the **latest published release** receives security fixes. Download it from
[Releases](https://github.com/Insanedoomed/autopiano-studio/releases/latest). Older tags remain available
for reference but are not maintained.

## Reporting a vulnerability

**Please do not open a public issue for a security problem.**

Use GitHub's private vulnerability reporting:
[**Report a vulnerability**](https://github.com/Insanedoomed/autopiano-studio/security/advisories/new).
This opens a private advisory visible only to the maintainer.

Include, when possible:

* the affected version (shown in **Appearance → About** or with `AutoPianoStudio.exe --version`),
* the Windows version and how you run the app (installer, portable zip or source),
* steps to reproduce, and the impact you believe it has,
* a proof of concept or log excerpt, with personal paths and song text removed.

Do not attach API tokens, passwords, signing keys, private song files or other personal data. If a
secret was exposed, revoke it first, then report it.

## Scope

This policy covers the application, installer, release files and the GitHub Actions workflows in this
repository. It does not cover:

* games' own anti-cheat or terms of service, or account actions taken by a game,
* third-party themes, songs, packs or MIDI files you choose to load,
* vulnerabilities in Windows itself or in PySide6/Qt. Report those upstream; tell us if this app needs
  a workaround.

## Release integrity

* Releases are built by the **CI** workflow from a tag, not uploaded by hand.
* CI runs the full test suite, both packaged self-tests, installer tests and both self-install tests.
* Every release includes `SHA256SUMS.txt`; verify downloads before running them.
* GitHub Actions workflows use pinned, GitHub-owned action commits and a read-only default token.
  The build job is read-only; publishing a tagged release runs in a separate job gated by the
  protected **release** environment, which requires the maintainer's approval. Fork pull requests
  receive a read-only token.
* Secret scanning and push protection are enabled for the repository.

## Response

This is a volunteer project, so response times vary. We will acknowledge a private report, investigate
it, and coordinate disclosure after a fix is available. Please give us reasonable time before publishing
details.
