# redistributable: what ships (the ISO and the installed system prebuilt into
# it) may hold unfree software only when its licence lets anyone pass it on
# (NVIDIA's driver, firmware, unrar). Anything else stops the build, instead
# of landing on a stick that can't be shared (CONTRIBUTING.md: Licensing).
# An installed computer's own rebuilds don't use this: there unfree is fine.
{ lib, ... }:
{
  nixpkgs.config.allowUnfree = lib.mkForce false;
  nixpkgs.config.allowUnfreePredicate =
    pkg:
    # Asked only about packages nixpkgs calls unfree (one without a licence isn't asked about).
    # An expression (AND, OR, WITH) has no `free` of its own: nixpkgs works it out.
    lib.all (
      l:
      builtins.isAttrs l
      && (
        if l ? licenseType then
          lib.licenses.isRedistributable l
        else
          (l.free or true) || (l.redistributable or false)
      )
    ) (lib.toList (pkg.meta.license or [ ]));
}
