#!/usr/bin/env python3
"""Validate Talos TOPF configuration and public-repo secret guardrails.

Runs on GitHub-hosted runners without any cluster credential or Age private key:
- verifies that TOPF files live under talos/ and not under the Flux path
  kubernetes/talos/ (Flux reconciles that directory recursively);
- validates YAML syntax for all tracked Talos files;
- enforces that every data value in talos/talsecret.sops.yaml is SOPS-encrypted
  with the expected Age recipient;
- rejects plaintext secret artifacts and high-confidence secret patterns;
- checks basic TOPF config references (versions, schematic, secrets bundle, nodes).
"""

from __future__ import annotations

import ipaddress
import re
import subprocess
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
TALOS_DIR = REPO / "talos"
FLUX_TALOS_DIR = REPO / "kubernetes" / "talos"
EXPECTED_AGE_RECIPIENT = "age1fcyhrk0yse8cx49cq398z2uaewp3vxzqek5uph0usgsthzvspppqjp7dru"

SECRET_PATTERNS = {
    # Split literals so secret scanners do not flag the validator source itself.
    "Age private key": re.compile(rb"AGE-" rb"SECRET-KEY-1[0-9A-Z]+"),
    "PEM private key": re.compile(
        rb"-----BEGIN " rb"[A-Z0-9 ]*PRIVATE " rb"KEY-----"
    ),
    "GitHub token": re.compile(
        rb"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github" rb"_pat_[A-Za-z0-9_]{20,})\b"
    ),
    "AWS access key": re.compile(rb"\bAKIA[0-9A-Z]{16}\b"),
}

FORBIDDEN_TALOS_NAMES = {
    "secrets.yaml",
    "secrets.yml",
    "talsecret.yaml",
    "talsecret.yml",
    "talenv.yaml",
    "talenv.yml",
    "kubeconfig",
    "talosconfig",
    "talosconfig.yaml",
    "talosconfig.yml",
    ".env-gw",
    ".prox-env",
    "support.zip",
}
FORBIDDEN_TALOS_DIRS = {"output", "clusterconfig", "talosconfig"}
FORBIDDEN_TALOS_SUFFIXES = (".key", ".pem", ".p12")

FORBIDDEN_FLUX_TALOS_FILES = {
    "kubernetes/talos/topf.yaml",
    "kubernetes/talos/schematic.yaml",
    "kubernetes/talos/talsecret.sops.yaml",
    "kubernetes/talos/talconfig.yaml",
    "kubernetes/talos/talenv.yaml",
    "kubernetes/talos/talsecret.yaml",
}
FORBIDDEN_FLUX_TALOS_PREFIXES = (
    "kubernetes/talos/all/",
    "kubernetes/talos/control-plane/",
    "kubernetes/talos/worker/",
    "kubernetes/talos/node/",
    "kubernetes/talos/output/",
    "kubernetes/talos/clusterconfig/",
    "kubernetes/talos/talosconfig/",
)

errors: list[str] = []
notes: list[str] = []


def fail(message: str) -> None:
    errors.append(message)


def load_all(path: Path) -> list[object]:
    return list(yaml.safe_load_all(path.read_text(encoding="utf-8")))


def main() -> int:
    tracked_raw = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z"],
        check=True,
        stdout=subprocess.PIPE,
    ).stdout
    tracked = [f for f in tracked_raw.decode("utf-8").split("\0") if f]
    tracked_set = set(tracked)
    talos_tracked = [f for f in tracked if f.startswith("talos/")]
    flux_tracked = [f for f in tracked if f.startswith("kubernetes/talos/")]

    # 1. Secret-artifact and Flux-path guardrails on tracked paths.
    for filename in talos_tracked:
        relative = Path(filename)
        parts = relative.parts
        name = parts[-1]
        if (
            name in FORBIDDEN_TALOS_NAMES
            or name.endswith(FORBIDDEN_TALOS_SUFFIXES)
            or any(part in FORBIDDEN_TALOS_DIRS for part in parts[1:-1])
        ):
            fail(f"forbidden plaintext secret artifact tracked: {filename}")

    for filename in flux_tracked:
        if (
            filename in FORBIDDEN_FLUX_TALOS_FILES
            or filename.startswith(FORBIDDEN_FLUX_TALOS_PREFIXES)
            or filename.endswith(FORBIDDEN_TALOS_SUFFIXES)
        ):
            fail(
                "non-Flux Talos artifact tracked under the Flux Kustomization path "
                f"kubernetes/talos/: {filename}"
            )

    required = {
        "talos/topf.yaml",
        "talos/schematic.yaml",
        "talos/talsecret.sops.yaml",
    }
    for filename in sorted(required):
        if filename not in tracked_set:
            fail(f"required file is missing or untracked: {filename}")

    # 2. YAML syntax for every tracked file under talos/.
    yaml_files = [
        f
        for f in talos_tracked
        if Path(f).suffix.lower() in (".yaml", ".yml", ".json")
    ]
    parsed_yaml: dict[str, list[object]] = {}
    for filename in yaml_files:
        path = REPO / filename
        try:
            docs = load_all(path)
        except yaml.YAMLError as exc:
            fail(f"invalid YAML in {filename}: {exc}")
            continue
        if not docs:
            fail(f"empty YAML file: {filename}")
        parsed_yaml[filename] = docs

    # 3. TOPF config structural checks (schema-level, no Age key needed).
    topf_doc = parsed_yaml.get("talos/topf.yaml")
    topf: dict[str, object] = {}
    if not isinstance(topf_doc, list) or len(topf_doc) != 1 or not isinstance(
        topf_doc[0], dict
    ):
        fail("talos/topf.yaml must contain a single YAML document mapping")
    else:
        topf = topf_doc[0]
        for key in (
            "clusterName",
            "clusterEndpoint",
            "kubernetesVersion",
            "talosVersion",
            "platform",
            "schematicId",
            "secretsPath",
            "nodes",
        ):
            if key not in topf:
                fail(f"talos/topf.yaml is missing required key: {key}")
        for key in ("kubernetesVersion", "talosVersion"):
            value = topf.get(key)
            if not isinstance(value, str) or not re.fullmatch(r"v\d+\.\d+\.\d+", value):
                fail(f"talos/topf.yaml {key} must look like vX.Y.Z, got: {value!r}")
        endpoint = topf.get("clusterEndpoint")
        if not isinstance(endpoint, str) or not endpoint.startswith("https://"):
            fail(f"talos/topf.yaml clusterEndpoint must be an https:// URL: {endpoint!r}")
        if topf.get("secretsPath") != "talsecret.sops.yaml":
            fail("talos/topf.yaml secretsPath must be talsecret.sops.yaml")
        if topf.get("schematicId") != "@schematic.yaml":
            fail("talos/topf.yaml schematicId must reference @schematic.yaml")
        nodes = topf.get("nodes")
        if not isinstance(nodes, list) or not nodes:
            fail("talos/topf.yaml nodes must be a non-empty list")
        else:
            for index, node in enumerate(nodes):
                if not isinstance(node, dict):
                    fail(f"talos/topf.yaml nodes[{index}] must be a mapping")
                    continue
                host = node.get("host")
                if not isinstance(host, str) or not re.fullmatch(
                    r"[a-z0-9][a-z0-9-]*", host
                ):
                    fail(f"talos/topf.yaml nodes[{index}].host is invalid: {host!r}")
                ip = node.get("ip")
                try:
                    ipaddress.ip_address(ip)
                except (ValueError, TypeError):
                    fail(f"talos/topf.yaml nodes[{index}].ip is invalid: {ip!r}")
                if not isinstance(node.get("role"), str) or not node["role"]:
                    fail(f"talos/topf.yaml nodes[{index}].role must be a non-empty string")

    schematic_doc = parsed_yaml.get("talos/schematic.yaml")
    if not isinstance(schematic_doc, list) or len(schematic_doc) != 1 or not isinstance(
        schematic_doc[0], dict
    ):
        fail("talos/schematic.yaml must contain a single YAML document mapping")
    else:
        extensions = (
            schematic_doc[0]
            .get("customization", {})
            .get("systemExtensions", {})
            .get("officialExtensions")
        )
        if not isinstance(extensions, list) or not extensions:
            fail("talos/schematic.yaml has no officialExtensions list")

    # 4. SOPS-Age structural guardrail for the Talos secrets bundle.
    talsecret_path = TALOS_DIR / "talsecret.sops.yaml"
    if talsecret_path.exists():
        try:
            talsecret = yaml.safe_load(talsecret_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            fail(f"talos/talsecret.sops.yaml is not valid YAML: {exc}")
            talsecret = None
        if not isinstance(talsecret, dict) or not isinstance(
            talsecret.get("sops"), dict
        ):
            fail("talos/talsecret.sops.yaml has no SOPS metadata block")
        else:
            sops = talsecret["sops"]
            age_entries = sops.get("age")
            if not isinstance(age_entries, list) or not age_entries:
                fail("talos/talsecret.sops.yaml has no SOPS age recipient")
            else:
                recipients = [
                    entry.get("recipient")
                    for entry in age_entries
                    if isinstance(entry, dict)
                ]
                if recipients != [EXPECTED_AGE_RECIPIENT]:
                    fail(
                        "talos/talsecret.sops.yaml Age recipients differ from the "
                        f"expected single recipient: {recipients!r}"
                    )
                for entry in age_entries:
                    if not isinstance(entry, dict) or not str(
                        entry.get("enc", "")
                    ).startswith("-----BEGIN AGE ENCRYPTED FILE-----"):
                        fail("talos/talsecret.sops.yaml SOPS age entry lacks encrypted data key")
            for sops_key in ("mac", "lastmodified", "version"):
                if sops_key not in sops:
                    fail(f"talos/talsecret.sops.yaml SOPS metadata lacks {sops_key}")

            def check_encrypted(value: object, path: str) -> None:
                if isinstance(value, dict):
                    for key, child in value.items():
                        check_encrypted(child, f"{path}.{key}")
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        check_encrypted(child, f"{path}[{index}]")
                elif not (
                    isinstance(value, str)
                    and value.startswith("ENC[")
                    and value.endswith("]")
                ):
                    fail(
                        "talos/talsecret.sops.yaml contains a non-ENC[...] value at "
                        f"{path}"
                    )

            for key, value in talsecret.items():
                if key != "sops":
                    check_encrypted(value, key)

            raw_secret = talsecret_path.read_text(encoding="utf-8")
            for marker in re.findall(r"-----BEGIN[^\n]*", raw_secret):
                if marker != "-----BEGIN AGE ENCRYPTED FILE-----":
                    fail(
                        "talos/talsecret.sops.yaml contains unexpected plaintext PEM marker: "
                        f"{marker[:60]}"
                    )

    # 5. High-confidence secret patterns in tracked Talos files.
    scanned = sorted(set(talos_tracked) | set(flux_tracked))
    for filename in scanned:
        path = REPO / filename
        if not path.is_file():
            continue
        raw = path.read_bytes()
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(raw):
                fail(f"{label} pattern found in tracked file: {filename}")

    # 6. Flux path compatibility: kubernetes/talos/ must only contain Kubernetes
    #    manifests (plus kustomization.yaml files), otherwise Flux's recursive
    #    kustomize build fails to decode resources.
    for filename in flux_tracked:
        if Path(filename).suffix.lower() not in (".yaml", ".yml"):
            continue
        path = REPO / filename
        try:
            docs = load_all(path)
        except yaml.YAMLError as exc:
            fail(f"invalid YAML in Flux path file {filename}: {exc}")
            continue
        is_kustomization_config = Path(filename).name == "kustomization.yaml"
        for index, doc in enumerate(docs, start=1):
            if doc is None:
                continue
            if not isinstance(doc, dict):
                fail(f"{filename} document {index} is not a YAML mapping")
                continue
            if not isinstance(doc.get("apiVersion"), str) or not isinstance(
                doc.get("kind"), str
            ):
                fail(f"{filename} document {index} lacks apiVersion/kind")
            if is_kustomization_config:
                continue
            metadata = doc.get("metadata")
            if not isinstance(metadata, dict) or not isinstance(
                metadata.get("name"), str
            ):
                fail(
                    f"{filename} document {index} lacks metadata.name "
                    "(non-Kubernetes YAML under the Flux path?)"
                )

    flux_kustomization = FLUX_TALOS_DIR / "flux-system" / "kustomization.yaml"
    if flux_kustomization.exists():
        try:
            kustomization_docs = load_all(flux_kustomization)
            if kustomization_docs and isinstance(kustomization_docs[0], dict):
                for resource in kustomization_docs[0].get("resources", []):
                    if not (flux_kustomization.parent / resource).exists():
                        fail(
                            "kubernetes/talos/flux-system/kustomization.yaml references "
                            f"missing resource: {resource}"
                        )
            else:
                fail("kubernetes/talos/flux-system/kustomization.yaml is empty")
        except yaml.YAMLError as exc:
            fail(f"invalid flux-system/kustomization.yaml: {exc}")
    else:
        fail("kubernetes/talos/flux-system/kustomization.yaml is missing")

    # 7. Summary.
    if errors:
        print("Talos validation failed:", file=sys.stderr)
        for message in errors:
            print(f"  - {message}", file=sys.stderr)
        return 1

    notes.append(f"tracked Talos files scanned: {len(talos_tracked)} (YAML parsed: {len(yaml_files)})")
    notes.append(f"Flux path kubernetes/talos/ files checked: {len(flux_tracked)}")
    notes.append(
        "talsecret.sops.yaml: all data values ENC[...] with expected Age recipient"
    )
    if topf:
        notes.append(
            "topf.yaml: Talos {talosVersion}, Kubernetes {kubernetesVersion}, nodes={nodes}".format(
                talosVersion=topf.get("talosVersion"),
                kubernetesVersion=topf.get("kubernetesVersion"),
                nodes=len(topf.get("nodes", [])),  # type: ignore[arg-type]
            )
        )
    for note in notes:
        print(f"[ok] {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
