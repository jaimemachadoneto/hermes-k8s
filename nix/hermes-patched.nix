# The `default` package of the Hermes flake, built from the pinned source with
# the patches in nix/patches/ (ADR 0012). It calls the package module of the
# Hermes flake on the patched source, so the package keeps the same dependency
# groups and build as upstream. The build fails when a patch does not apply.
#
# nix/uv-lock-overrides.json then sets a newer version of some Python packages
# in uv.lock (a fix that upstream has not pinned yet). The build fails when the
# lock does not have the version that an override expects.
#
# The module comes from the patched source, which is a derivation, so the
# evaluation imports from a derivation. The patches change only Python files
# and uv.lock.
{
  hermes,
  system,
}:
let
  pkgs = hermes.inputs.nixpkgs.legacyPackages.${system};
  inherit (pkgs) lib;

  patches = map (name: ./patches + "/${name}") (
    lib.filter (lib.hasSuffix ".patch") (lib.attrNames (builtins.readDir ./patches))
  );

  src = pkgs.applyPatches {
    name = "hermes-agent-source";
    src = hermes;
    inherit patches;
    nativeBuildInputs = [ pkgs.python3 ];
    postPatch = ''
      python3 ${./uv-lock-override.py} uv.lock ${./uv-lock-overrides.json}
    '';
  };

  # The flake-parts module of upstream; `self` gives the revision metadata.
  module = import "${src}/nix/packages.nix" {
    inputs = hermes.inputs // {
      self = hermes;
    };
  };
in
(module.perSystem {
  inherit pkgs lib;
  inputs' = { };
}).packages.default
