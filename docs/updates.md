# Dependency updates

Every update reaches `main` through a pull request. Automation proposes, the
required checks validate, and a human reviews and merges. Merging to `main` is
the deployment trigger: Flux reconciles from it.

## Who updates what

| Dependency | Updater | Where it is configured |
| --- | --- | --- |
| Workload container images (the 20 `ImagePolicy` objects) | Flux image automation | `kubernetes/talos/flux-system/image-updater.yaml` plus `$imagepolicy` markers in manifests |
| Image update PR (`flux-auto-images-updates` -> `main`) | `staging-auto-pr.yaml` + `.github/scripts/image-update-pr.py` | `.github/workflows/staging-auto-pr.yaml` |
| Helm chart versions, `OCIRepository` / `GitRepository` refs | Renovate (`flux` manager) | `renovate.json` |
| Talos release (`talos/topf.yaml` + `TalosUpgrade`) | Renovate (`custom.regex`, approvazione dashboard) | `renovate.json` |
| Kubernetes release (`talos/topf.yaml` + `KubernetesUpgrade` + immagine kubelet) | Renovate (`custom.regex`, approvazione dashboard) | `renovate.json` |
| GitHub Actions and `docker://` pins, Dockerfile base images | Renovate | `renovate.json` |
| OpenSearch `tag@digest` (release + CI test image), qbittorrent-operator commit | Renovate (regex managers) | `renovate.json` |
| Ditto upstream revision | `ditto-upstream-bump.yaml` (weekly PR) | `containers/ditto/upstream-revision` |
| Proton Drive CLI version + SHA-256 | `proton-drive-bump.yaml` (weekly PR) | `containers/proton-drive-backup/Dockerfile` |
| Flux controllers (`gotk-components.yaml`) | `flux-upgrade.yaml` (weekly PR) | `kubernetes/talos/flux-system/gotk-components.yaml` |

Renovate is told to ignore `gotk-components.yaml`: the manifest is generated,
and bumping only its version comment would leave it inconsistent.

## How custom images flow

1. A bump PR changes `containers/ditto/upstream-revision` or the Proton CLI
   version in the Dockerfile.
2. The image workflow builds and tests the image on that PR (`pull_request`).
3. After merge, the workflow publishes `ghcr.io/fonzdm/<image>:build-<timestamp>-<sha8>`.
4. Flux image automation (`nostr-ditto-imagepolicy`, `proton-drive-backup-imagepolicy`)
   sees the new tag, pushes to `flux-auto-images-updates`, and the image PR is opened.
5. `flate` validates the rendered diff; review and merge deploys it.

Images are only published from `main`; PR builds never push.

## Version ranges

Ranges live in the `ImagePolicy`. Widening a range (for example moving the
Immich vector DB from `0.3.x` to `0.4.x`, or rnostr/blossom/cordn minors) is a
deliberate edit to `image-updater.yaml`.

| Policy | Range / rule |
| --- | --- |
| `cloudflared` | CalVer `>=2026.9.1` |
| `busybox` | `1.x` |
| `alpine` | `>=3.19 <4` (raid-explorer) |
| `slskd` | semver `>=0.26.0` |
| `flaresolverr` | `v3.x`, `>=3.5.0` |
| `matter-server` | `stable` alias, tracked by digest |
| `immich-vectorchord` | tag `16-0.3.x` only (database extension upgrades are manual) |
| `proton-drive-backup`, `nostr-ditto` | newest `build-<timestamp>-<sha8>` |
| `rustdesk-server` | semver `>=1.1.15 <1.2.0` |
| `kavita` | semver `>=0.9.2 <0.10.0` |

## Adding a new app

- Pin the chart `version:` in its `HelmRelease` so Renovate can bump it.
- Pin the image in the manifest and add an `ImageRepository` + `ImagePolicy` to
  `image-updater.yaml`, then mark the fields:
  - Helm values: `# {"$imagepolicy": "flux-system:<name>-imagepolicy:name|tag|digest"}` on `repository`, `tag`, `digest`.
  - Raw manifests: one `# {"$imagepolicy": "flux-system:<name>-imagepolicy"}` on the `image:` line (use `digestReflectionPolicy: Always` for `name:tag@digest`).
- If the image is built here, add a workflow that tests on `pull_request` and only publishes on `main`.

## Intentionally not covered

- Disabled in kustomizations (no policy until re-enabled): sonarr, radarr, sabnzbd,
  Immich server release, GitHub runner controller (the summerwind project is archived),
  NetBird relay.
- Images defined by a chart's defaults (Jellyfin, Audiobookshelf, Frigate, iperf3,
  CloudNativePG, qbittorrent): updated when the chart is bumped.
- Frigate and iperf3 releases are not deployed in the cluster, so their chart
  versions are not pinned yet. Pin them when enabling.
- Image digests are not pinned inside `opensearch`'s chart `tag` by Flux; Renovate keeps `tag@digest`.

## One-time repository setup

- Install the Renovate GitHub App (or self-host Renovate) for `fonzdm/beehive`.
- Secret `PR_PAT` must be able to push branches and open PRs; PRs it opens trigger
  the validation workflows (PRs from `GITHUB_TOKEN` do not).
- Protect `main`: require `Build Success` and the relevant image build
  checks, and require a review. Without this, nothing enforces the gate.

## Rollback

Revert the merge commit on `main`; Flux reconciles back to the previous
pins. For stateful apps (OpenSearch, Immich DB, Home Assistant) check release
notes for one-way migrations before merging and keep a backup first.
