{
  # makes the derivations new, so that a test run builds all of them
  run ? "",
}:
let
  flake = builtins.getFlake (toString ./../..);
  pkgs = import flake.inputs.nixpkgs { };
  mk = name: script: pkgs.runCommand name { inherit run; } script;
  # built for `skipped`, but not referenced by its output
  tool = mk "tool" "echo tool > $out";
in
rec {
  kept = mk "kept" "echo kept > $out";
  skipped = mk "skipped" "cat ${tool} > $out";
  # filtered out as well, but in the runtime closure of `dependent`
  dependency = mk "dependency" "echo dependency > $out";
  dependent = mk "dependent" "echo ${dependency} > $out";
}
