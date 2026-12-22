# hermes-k8s

## Sandbox image

The flake builds the sandbox image with `dockerTools`.

- `build` builds the image.
- `flake-check` runs `nix flake check`. The check reads the image: the user,
  the entrypoint, the tools and `nix.conf`.
- `push-image` pushes the image to `ghcr.io/jaimemachadoneto/hermes-sandbox`
  and prints the digest. The token of `gh` needs the scope `write:packages`.

An agent gets a program that is not in the image with
`nix shell nixpkgs#<package> -c <command>`. The paths come through the Nix
cache. `/etc/nix/registry.json` pins `nixpkgs` to the `nixpkgs` input of the
flake, so a tool from `nix shell` has the same versions as the image. When a
tool is used often, add it to the package list of the image and to the check.

## Hermes patches

The Hermes image builds Hermes from the pinned tag with the patches in
`nix/patches/` (ADR 0012). Each patch changes only files of upstream and adds
an upstream-style test. `check` applies each patch to the Hermes of the tests
and runs its tests. When you update Hermes, run `check` and `flake-check`. If
a patch does not apply, make the patch again against the new tag. When
upstream has the fix, remove the patch.

`nix/uv-lock-overrides.json` sets a newer version of a Python package in the
`uv.lock` of Hermes, for a security fix that upstream has not pinned yet. Each
entry names the version that the lock must have now, so the build fails when a
new Hermes tag changes the package. When the Hermes lock has the fix, remove the
entry. `check` tests the script, and the image check reads the version.
