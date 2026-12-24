"""Push build outputs to a Cachix binary cache."""

import json
import shutil
import sys
from pathlib import Path

from .build import BuildResult, BuildResults
from .utils import run_command

LICENSE_EXPR = """
p: let
  meta = p.meta or {};
  license = meta.license or [];
  licenses = if builtins.isList license then license else [license];
in {
  unfree = meta.unfree or (builtins.any (l: !(l.free or true)) licenses);
  outputs =
    map (o: builtins.unsafeDiscardStringContext p.${o}.outPath)
    (p.outputs or ["out"]);
}
"""


def collect_store_paths(results: BuildResults) -> list[str]:
    """Collect store paths from successful builds.

    A build's output_path may contain multiple newline-separated paths
    (multi-output derivations via --print-out-paths).
    """
    paths: list[str] = []
    for result in results.successful:
        if not result.output_path:
            continue
        paths.extend(
            line.strip() for line in result.output_path.splitlines() if line.strip()
        )
    return paths


def is_unfree(flake_path: Path, result: BuildResult) -> bool:
    """Whether a built package's license is unfree.

    Anything that can't be confirmed as free counts as unfree: a failing
    evaluation, or a flake that no longer evaluates to the built outputs.
    """
    evaluated = run_command(
        [
            "nix",
            "eval",
            "--json",
            f"{flake_path}#{result.derivation.attr_path}",
            "--apply",
            LICENSE_EXPR,
        ],
        check=False,
    )
    if evaluated.returncode != 0:
        return True
    info = json.loads(evaluated.stdout)
    built = (result.output_path or "").split()
    return info["unfree"] or not set(built) <= set(info["outputs"])


def without_unfree(flake_path: Path, results: BuildResults) -> BuildResults:
    """Drop successful builds of unfree packages."""
    kept = []
    for result in results.successful:
        if is_unfree(flake_path, result):
            print(f"Not pushing unfree package {result.derivation.attr_path}")
        else:
            kept.append(result)
    return BuildResults(results=kept)


def push_to_cachix(cache: str, results: BuildResults) -> bool:
    """Push successful build outputs to a Cachix cache.

    Requires the `cachix` executable in PATH and authentication via
    CACHIX_AUTH_TOKEN (or an existing cachix config).

    Returns True if the push succeeded (or there was nothing to push).
    """
    paths = collect_store_paths(results)
    if not paths:
        print("No store paths to push to cachix.")
        return True

    if shutil.which("cachix") is None:
        print(
            "Error: cachix executable not found in PATH "
            "(install it, e.g. `nix profile add nixpkgs#cachix`)",
            file=sys.stderr,
        )
        return False

    print(f"\nPushing {len(paths)} store path(s) to cachix cache '{cache}'...")

    result = run_command(["cachix", "push", cache, *paths], check=False)

    if result.returncode != 0:
        error = result.stderr.strip() if result.stderr else "cachix push failed"
        print(f"Error pushing to cachix: {error}", file=sys.stderr)
        return False

    print(f"✅ Pushed {len(paths)} path(s) to '{cache}'")
    return True
