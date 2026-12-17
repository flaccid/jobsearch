# JobSearch releases

Use one [GitHub release](https://github.com/flaccid/jobsearch/releases) for the app and both optional Chromium extensions. This process applies to new tags; it does not backfill `v0.1.0`.

## Install and verify

Download `jobsearch-review-X.Y.Z.zip` (Review & Prefill), `jobsearch-qualifier-X.Y.Z.zip` (Qualifier) and `SHA256SUMS` into an empty directory. On Linux run:

```sh
sha256sum --check SHA256SUMS
unzip 'jobsearch-review-*.zip' -d review
unzip 'jobsearch-qualifier-*.zip' -d qualifier
```

Both checks should report `OK`. In Chromium's extension manager enable **Developer mode**, choose **Load unpacked** and select each extracted directory you need. Set the trusted workbench URL in each extension's options and test with fictional data. For upgrades, replace the contents of the same directories, reload the extensions and confirm their destinations.

The ZIP filenames use the app version. Each manifest keeps its own numeric `version` for Chromium; `version_name` also identifies the matching JobSearch release. Include both versions when reporting a problem.

For Git tag `vX.Y.Z`, the Linux AMD64 app image is `ghcr.io/flaccid/jobsearch:X.Y.Z`. There are no floating tags. Copy the full `ghcr.io/flaccid/jobsearch@sha256:…` reference from the release notes for a pinned pull:

```sh
docker pull "$IMAGE"  # set IMAGE to the pinned reference first
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$IMAGE"
```

Compare the revision with the full commit ID of the release tag. Before upgrading, verify a backup and retain the previous image digest. Startup runs migrations. If recovery is necessary, stop the new instance and restore the matching pre-upgrade data before starting the previous image. See the [production guide](production.md).

## Maintainer procedure

1. Restrict creation, updates and deletion of `v*` tags to release maintainers with repository rulesets. Allow Actions to write releases and GHCR packages. For an existing package grant this repository Actions write access. GHCR packages start private by default: after the first push, set the package visibility to public and verify an anonymous pull.
2. Choose a new stable `vMAJOR.MINOR.PATCH` tag on a reviewed `main` commit. Use decimal components without leading zeros. Review the changes since the prior tag, including migrations, extension permissions and any required configuration changes. Bump each changed extension's numeric manifest version independently.
3. Preview the bundles locally from **committed HEAD**. Each extension directory is shipped in full, plus `LICENSE` and `NOTICE`. Keep fixtures and development files outside those directories.

   ```sh
   out=$(mktemp -d)
   python3 .github/package_extensions.py v0.2.0 "$out"
   for file in "$out"/*.zip; do unzip -l "$file"; done
   ```

4. Push the new tag alone to the upstream repository. This starts [Release checks](../.github/workflows/check.yml). After all checks pass, a fresh runner builds from the tagged Git archive, smoke-tests the exact app image, pushes it to GHCR and creates a GitHub release with the digest, generated notes, ZIPs and checksums. The separate offsite uploader is tested only. Branches, pull requests and manual runs do not publish.
5. Check the published downloads and image as described above. Add upgrade instructions to the release notes if needed.

If checks fail before publication, rerun transient failures or fix the source and cut a new tag. If the image already exists, the job stops rather than replacing it. For an interrupted release, verify the registry digest and revision against the original run, rebuild the ZIPs from that exact tag, run `sha256sum *.zip > SHA256SUMS` in the output directory and complete the matching GitHub release manually. If provenance is uncertain, use a fresh version. Never move an existing release tag.
