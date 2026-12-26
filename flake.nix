{
  description = "Use Gungi engines that speak the Universal Gungi Interface (UGI), from Python";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs =
    { self, nixpkgs }:
    let
      inherit (nixpkgs) lib;

      forEachSystem =
        make:
        lib.genAttrs [
          "x86_64-linux"
          "aarch64-linux"
          "x86_64-darwin"
          "aarch64-darwin"
        ] (system: make nixpkgs.legacyPackages.${system});

      # The library for one Python, after all its tests have passed.
      library =
        pkgs: python:
        python.pkgs.buildPythonPackage {
          pname = "ugi-client";
          version = builtins.head (
            builtins.match ".*__version__ = \"([^\"]+)\".*" (builtins.readFile ./src/ugi_client/__init__.py)
          );
          pyproject = true;
          src = self;
          build-system = [ python.pkgs.hatchling ];
          pythonImportsCheck = [
            "ugi_client"
            "ugi_client.sync"
          ];
          nativeCheckInputs = [
            python.pkgs.pytestCheckHook
            python.pkgs.jsonschema
          ]
          ++ generator pkgs;
          meta = {
            description = "Use Gungi engines that speak the Universal Gungi Interface (UGI)";
            license = lib.licenses.mit;
          };
        };

      generator = pkgs: [
        pkgs.datamodel-code-generator
        pkgs.ruff
      ];

      # A copy of the repository in which a command has to succeed.
      check =
        pkgs: name: tools: command:
        pkgs.runCommand "ugi-client-${name}" { nativeBuildInputs = tools; } ''
          cp --recursive --no-preserve=mode ${self} source
          cd source
          export HOME=$TMPDIR
          ${command}
          touch $out
        '';

      typeChecker =
        pkgs:
        pkgs.python3.withPackages (python: [
          python.jsonschema
          python.mypy
          python.pytest
        ]);
    in
    {
      packages = forEachSystem (pkgs: {
        default = library pkgs pkgs.python3;
      });

      devShells = forEachSystem (pkgs: {
        default = pkgs.mkShell {
          packages = [
            (typeChecker pkgs)
            pkgs.nixfmt
          ]
          ++ generator pkgs;
          shellHook = ''
            export PYTHONPATH=$PWD/src''${PYTHONPATH:+:$PYTHONPATH}
          '';
        };
      });

      apps = forEachSystem (pkgs: {
        generate = {
          type = "app";
          meta.description = "Make src/ugi_client/types again. Run it in the root of the repository";
          program = lib.getExe (
            pkgs.writeShellApplication {
              name = "generate";
              runtimeInputs = [ pkgs.python3 ] ++ generator pkgs;
              text = "python tools/generate_types.py";
            }
          );
        };
      });

      formatter = forEachSystem (
        pkgs:
        pkgs.writeShellApplication {
          name = "format";
          runtimeInputs = [
            pkgs.nixfmt
            pkgs.ruff
          ];
          text = ''
            ruff format
            nixfmt flake.nix
          '';
        }
      );

      checks = forEachSystem (
        pkgs:
        {
          build = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
          format = check pkgs "format" [ pkgs.nixfmt pkgs.ruff ] ''
            ruff format --check
            nixfmt --check flake.nix
          '';
          lint = check pkgs "lint" [ pkgs.ruff ] "ruff check";
          types = check pkgs "types" [ (typeChecker pkgs) ] ''
            for platform in linux darwin win32; do
              mypy --platform $platform
            done
          '';
          generated = check pkgs "generated" (generator pkgs ++ [ pkgs.python3 ]) ''
            python tools/generate_types.py
            diff --recursive ${self}/src src
          '';
          protocol = check pkgs "protocol" [ ] ''
            cd spec
            sha256sum --check SHA256SUMS
          '';
        }
        # Each of these builds the library and runs all tests, as `build` does.
        // lib.mapAttrs (_: library pkgs) {
          python311 = pkgs.python311;
          python312 = pkgs.python312;
          python314 = pkgs.python314;
        }
      );
    };
}
