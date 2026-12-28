# The sandbox image: the shared tools, Nix and devenv. The pod runs it as uid
# 10000 with a read-only root file system, and it mounts a volume at /nix and
# at /workspace. The volume at /nix hides the store of the image, so nothing
# here may depend on a Nix daemon or on state in /nix/var.
{ pkgs, pkgs-unstable, nixpkgs }:
let
  inherit (pkgs) lib;
  uid = "10000";

  # Tools on demand (ticket 27): `nix shell nixpkgs#<package>` must give the
  # versions of the image, not the nixpkgs-unstable of the global registry.
  # The system registry pins `nixpkgs` to the flake input of the image.
  registry = pkgs.writeText "registry.json" (builtins.toJSON {
    version = 2;
    flakes = [
      {
        from = {
          type = "indirect";
          id = "nixpkgs";
        };
        to = {
          type = "github";
          owner = "NixOS";
          repo = "nixpkgs";
          inherit (nixpkgs) rev narHash lastModified;
        };
      }
    ];
  });

  # The service of the Nix cache in home-ops (namespace system).
  nixCache = "http://nix-cache.system.svc.cluster.local:8501";
  publicKeys = [
    "cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY="
    "devenv.cachix.org-1:w1cLUi8dv3hnoSPGAuibQv+f9TZLr6cv/Hm9XgU50cw="
    "nix-community.cachix.org-1:mB9FSh9qf2dCimDSUo8Zy7bkq5CX+/rkCWyvRCYg3Fs="
  ];

  tools = with pkgs; [
    git
    gh
    openssh
    bashInteractive
    coreutils
    findutils
    gnugrep
    gnused
    gawk
    ripgrep
    fd
    jq
    curl
    gnutar
    gzip
    unzip
    which
    # Pillow: the Screen pane of Hermes grabs its thumbnail in the sandbox (ticket 25).
    (python3.withPackages (ps: [ ps.pillow ]))
    nix
    # direnv of nixos-26.05 has an old golang.org/x/mod with HIGH CVEs (the release scan).
    pkgs-unstable.direnv
    pkgs-unstable.devenv
  ];

  # The screen of the browser (ticket 25): the binaries of REQUIRED_BINARIES in
  # tools/bot_desktop/runtime.py of Hermes, and what its launcher.sh also runs (xset,
  # xsetroot, setsid, a terminal for the person who takes over). Hermes checks them with
  # `command -v` in a plain exec, so they must be on PATH, not behind `nix shell`.
  screen = with pkgs; [
    tigervnc
    xfwm4
    xfce4-panel
    xfdesktop
    xfce4-settings
    xfce4-terminal
    dbus
    xauth
    xdpyinfo
    setxkbmap
    xprop
    xset
    xsetroot
    util-linux
    hicolor-icon-theme
    adwaita-icon-theme
    dejavu_fonts
    chromium
  ];
  fontsConf = pkgs.makeFontsConf { fontDirectories = [ pkgs.dejavu_fonts ]; };
  # Hermes finds the browser at $PLAYWRIGHT_BROWSERS_PATH/chromium-*/chrome-linux64/chrome and
  # never downloads one in the sandbox. No nixpkgs build has the Playwright revision of Hermes;
  # Hermes drives the browser with raw CDP, so the Chromium of the pinned nixpkgs is enough.
  playwrightDir = "opt/playwright/chromium-${pkgs.chromium.version}/chrome-linux64";

  # The builder of a Nix base (ADR 0003). The Nix base Job runs it, and the init step of a
  # sandbox does the same copy with a shell script in `sandbox_spec.py`.
  builder = pkgs.writeShellApplication {
    name = "nix-base-build";
    runtimeInputs = with pkgs; [
      coreutils
      git
      nix
      pkgs-unstable.devenv
    ];
    text = builtins.readFile ./nix-base-build.sh;
  };

  contents = tools ++ screen ++ [
    builder
    pkgs.dockerTools.binSh
    pkgs.dockerTools.caCertificates
    pkgs.tini
  ];

  # The Nix database of the volume lists no path at the start. This file lists each store path
  # of the image, so that Nix keeps the paths that the copy brings instead of fetching them.
  registration = "${pkgs.closureInfo { rootPaths = contents; }}/registration";
in
pkgs.dockerTools.buildLayeredImage {
  name = "ghcr.io/jaimemachadoneto/hermes-sandbox";
  inherit contents;
  extraCommands = ''
    mkdir -p usr/bin workspace tmp home/sandbox etc/nix etc/sandbox run/secrets/github

    # These are real files, not links into the store: the volume at /nix hides
    # the store, and the user lookup must work before the Nix base is ready.
    # Kubernetes resolves the user by number, but some CLIs read the name and
    # the home directory from /etc/passwd.
    printf '%s\n' 'root:x:0:0::/root:/bin/sh' \
      'sandbox:x:${uid}:${uid}::/home/sandbox:/bin/bash' > etc/passwd
    printf '%s\n' 'root:x:0:' 'sandbox:x:${uid}:' > etc/group

    # No daemon and no build users: Nix runs as one user. The Nix sandbox
    # needs user namespaces, which the pod does not allow (ADR 0003).
    #
    # The Nix cache (ncps) is the first substituter. The three public caches
    # stay as a fallback. A sandbox then works when the Nix cache is down.
    # ncps passes the upstream signatures through and has no key of its own.
    # Trust only the keys of the upstream caches.
    printf '%s\n' 'sandbox = false' 'build-users-group =' \
      'experimental-features = nix-command flakes' \
      'substituters = ${nixCache} https://cache.nixos.org https://devenv.cachix.org https://nix-community.cachix.org' \
      'trusted-public-keys = ${lib.concatStringsSep " " publicKeys}' \
      > etc/nix/nix.conf

    # The GitHub tokens (ADR 0008). The plugin mounts the Secret of the profile at
    # /run/secrets/github. A command is `bash -c`, not a login shell, so BASH_ENV
    # (see Env) makes bash read the script for each command, and /etc/profile reads
    # it for a login shell. git has no need of the script: its credential helpers read
    # the files. The system file of git is in the store by default, so Env sets it.
    cp ${./sandbox-github-env.sh} etc/sandbox/github-env.sh
    cp ${./sandbox-gitconfig} etc/gitconfig
    printf '%s\n' '. /etc/sandbox/github-env.sh' > etc/profile

    # The init step of a sandbox and the builder read this file.
    cp ${registration} etc/nix/registration
    cp ${registry} etc/nix/registry.json

    # The screen (ticket 25). The dbus of Nix reads /etc/dbus-1/session.conf, and fontconfig
    # reads /etc/fonts/fonts.conf. Real files, as above. The dbus package links /etc/dbus-1 to
    # its own etc, where session.conf is an empty stub: the real one is in share/dbus-1.
    rm -rf etc/dbus-1 etc/fonts
    mkdir -p etc/dbus-1 etc/fonts ${playwrightDir}
    # dbus-daemon reads /etc/dbus-1/session.conf, and the file in share includes that path:
    # remove that line, or the copy includes itself and the session does not start.
    sed '\|<include[^>]*>/etc/dbus-1/session.conf</include>|d' \
      ${pkgs.dbus}/share/dbus-1/session.conf > etc/dbus-1/session.conf
    cp ${fontsConf} etc/fonts/fonts.conf
    ln -s ${pkgs.chromium}/bin/chromium ${playwrightDir}/chrome

    ln -s ${pkgs.tini}/bin/tini usr/bin/tini
    ln -s ${pkgs.coreutils}/bin/env usr/bin/env
    # Clear setgid: a directory can inherit it on the runner (fsGroup), and the
    # syscall filter of Nix refuses a chmod that keeps it.
    chmod a+rwx,g-s,+t tmp
  '';
  fakeRootCommands = ''
    chown ${uid}:${uid} workspace home/sandbox
  '';
  config = {
    User = "${uid}:${uid}";
    WorkingDir = "/workspace";
    Entrypoint = [
      "/usr/bin/tini"
      "--"
    ];
    Cmd = [
      "sleep"
      "infinity"
    ];
    Env = [
      "HOME=/home/sandbox"
      "USER=sandbox"
      "PATH=/bin:/usr/bin"
      "SSL_CERT_FILE=/etc/ssl/certs/ca-bundle.crt"
      "NIX_SSL_CERT_FILE=/etc/ssl/certs/ca-bundle.crt"
      "BASH_ENV=/etc/sandbox/github-env.sh"
      "GIT_CONFIG_SYSTEM=/etc/gitconfig"
      "PLAYWRIGHT_BROWSERS_PATH=/opt/playwright"
    ];
  };
}
// {
  inherit builder registration;
}
